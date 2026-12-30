"""Optional SCRFD-10G on CPU. Accept verified bundled or user-installed weights.

The archive digest comes from the publisher's GitHub release asset metadata:
https://api.github.com/repos/deepinsight/insightface/releases/tags/model-zoo
The ONNX digest is the SHA-256 of det_10g.onnx in that verified archive.
Model terms: https://github.com/deepinsight/insightface/tree/master/model_zoo
"""

import hashlib
import os
import tempfile
import time
import urllib.request
import zipfile
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

URL = "https://github.com/deepinsight/insightface/releases/download/model-zoo/buffalo_l.zip"
ARCHIVE_SIZE = 288621354
ARCHIVE_SHA256 = "80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f"
FILENAME = "det_10g.onnx"
BUNDLED = Path(__file__).resolve().parent / "models" / FILENAME
MODEL_SIZE = 16923827
MODEL_SHA256 = "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91"


def _path():
    root = Path(os.getenv("FACEKEEPER_HOME") or Path.home() / ".facekeeper")
    return root / "models" / FILENAME


@lru_cache(maxsize=1)
def _verified(path, inode, mtime, ctime):
    with path.open("rb") as source:
        data = source.read(MODEL_SIZE + 1)
    if hashlib.sha256(data).hexdigest() == MODEL_SHA256:
        return data


def _resolve():
    for path in (BUNDLED, _path()):
        try:
            st = path.stat()
            if st.st_size == MODEL_SIZE:
                data = _verified(path, st.st_ino, st.st_mtime_ns, st.st_ctime_ns)
                if data:
                    return path, data
        except OSError:
            continue
    return _path(), None


def _model():
    return _resolve()[1]


def info():
    path, data = _resolve()
    return dict(
        name="SCRFD-10G",
        ready=bool(data),
        bundled=bool(data) and path == BUNDLED,
        path=str(path),
        size=MODEL_SIZE,
        sha256=MODEL_SHA256,
        url=URL,
        device="CPU",
        license="InsightFace 权重仅限非商业研究，其他用途需另获许可",
    )


def import_model(path):
    """Read a pinned ONNX or the complete official buffalo_l.zip. Never extract paths."""
    with open(path, "rb") as src:
        size = os.fstat(src.fileno()).st_size
        if size == ARCHIVE_SIZE:
            if hashlib.file_digest(src, "sha256").hexdigest() != ARCHIVE_SHA256:
                raise ValueError("模型压缩包校验失败，请使用官方 buffalo_l.zip")
            with zipfile.ZipFile(src) as archive:
                data = archive.read(FILENAME)
        else:
            data = src.read(MODEL_SIZE + 1)
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("模型校验失败，请使用官方 buffalo_l.zip 或其中的 det_10g.onnx")
    target = _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / FILENAME
        staged.write_bytes(data)
        staged.replace(target)
    _verified.cache_clear()
    return info()


def download_model():
    """Caller must first obtain explicit confirmation of permission to use these weights."""
    with tempfile.TemporaryDirectory() as folder:
        archive = Path(folder) / "buffalo_l.zip"
        deadline = time.monotonic() + 300
        with urllib.request.urlopen(URL, timeout=30) as response, archive.open("xb") as target:
            remaining = ARCHIVE_SIZE
            while remaining:
                if time.monotonic() >= deadline:
                    raise TimeoutError("模型下载超时，请重试或离线导入")
                chunk = response.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("模型下载不完整，请重试")
                target.write(chunk)
                remaining -= len(chunk)
        return import_model(archive)


@lru_cache(maxsize=1)
def _session(data):
    # CPU sessions can be shared across scan workers. Avoid per-worker thread pools.
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    # The export declares fixed output sizes even though it supports dynamic inputs.
    options.log_severity_level = 3
    return ort.InferenceSession(data, sess_options=options, providers=["CPUExecutionProvider"])


def detect(frame, threshold=0.25):
    """One pass on BGR pixels, returning (left, top, width, height, score) tuples."""
    data = _model()
    if not data:
        raise RuntimeError("SCRFD-10G 缺失或校验失败，请重新导入")
    net = _session(data)
    h, w = frame.shape[:2]
    padded = cv2.copyMakeBorder(frame, 0, -h % 32, 0, -w % 32, cv2.BORDER_CONSTANT)
    blob = cv2.dnn.blobFromImage(padded, 1 / 128, mean=(127.5,) * 3, swapRB=True)
    # Score / distance heads at strides 8, 16 and 32. Ignore the landmark heads.
    outputs = net.run(["448", "451", "471", "474", "494", "497"], {net.get_inputs()[0].name: blob})
    boxes, scores = [], []
    for i, stride in enumerate((8, 16, 32)):
        confidence = outputs[i * 2].ravel()
        offsets = outputs[i * 2 + 1]
        for idx in np.flatnonzero(confidence >= threshold):
            # Two anchors per cell. Distances are expressed in units of stride.
            row, col = divmod(int(idx) // 2, padded.shape[1] // stride)
            left, top, right, bottom = map(float, offsets[idx] * stride)
            x, y = max(0.0, col * stride - left), max(0.0, row * stride - top)
            bw, bh = min(w, col * stride + right) - x, min(h, row * stride + bottom) - y
            if bw > 0 and bh > 0:
                boxes.append([x, y, bw, bh])
                scores.append(float(confidence[idx]))
    keep = cv2.dnn.NMSBoxes(boxes, scores, 0.0, 0.4)
    return [(*boxes[i], scores[i]) for i in keep]
