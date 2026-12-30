"""Local face detection. Coordinates always refer to the EXIF-oriented original."""

import hashlib
import math
import os
import tempfile
import threading
import urllib.request
from concurrent.futures import CancelledError
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

try:
    import pillow_heif
except ImportError:
    pass  # Other formats remain usable on platforms without HEIF.
else:
    pillow_heif.register_heif_opener()

# Parallelism belongs to the scan pool, not a second pool per inference.
cv2.setNumThreads(1)
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
MODEL_SIZE = 232589
MODEL_URL = (
    "https://raw.githubusercontent.com/ShiqiYu/YuNet.train/"
    "3e238d4f3653cfcc0e17ec8f744146a845967a00/onnx/yunet_s_640_640.onnx"
)
BUNDLED = Path(__file__).resolve().parent / "models" / "yunet.onnx"
_local = threading.local()
_gpu_failed = threading.Event()


def _user_path():
    root = Path(os.getenv("FACEKEEPER_HOME") or Path.home() / ".facekeeper")
    return root / "models" / "yunet.onnx"


@lru_cache(maxsize=4)
def _verified(path, size, mtime):
    if size == MODEL_SIZE:
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() == MODEL_SHA256:
            return data


def _model():
    for path in (_user_path(), BUNDLED):
        try:
            st = path.stat()
            data = _verified(path, st.st_size, st.st_mtime_ns)
            if data:
                return path, data
        except OSError:
            continue
    return _user_path(), None


def _install(data):
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("模型校验失败，请使用官方 YuNet 2023mar 完整文件")
    target = _user_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, target)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    _verified.cache_clear()
    return model_info()


def import_model(path):
    with open(path, "rb") as source:
        return _install(source.read(MODEL_SIZE + 1))


def download_model():
    with urllib.request.urlopen(MODEL_URL, timeout=30) as response:
        return _install(response.read(MODEL_SIZE + 1))


def _gpu():
    if _gpu_failed.is_set():
        return False
    try:
        return (
            cv2.ocl.useOpenCL()
            and cv2.ocl.Device_getDefault().type() & cv2.ocl.Device_TYPE_GPU
            and cv2.dnn.DNN_TARGET_OPENCL in cv2.dnn.getAvailableTargets(cv2.dnn.DNN_BACKEND_OPENCV)
        )
    except cv2.error:
        return False


def model_info():
    path, data = _model()
    return dict(
        name="YuNet",
        version="2023mar",
        size=MODEL_SIZE,
        ready=bool(data),
        path=str(path),
        license="MIT",
        sha256=MODEL_SHA256,
        url=MODEL_URL,
        auxiliary="OpenCV Haar 正脸与侧脸",
        # A graphics driver probe can block. Probe only on the scan worker.
        device="自动选择 OpenCL 或 CPU",
    )


def _infer(frame, model, review, gpu):
    size = frame.shape[1], frame.shape[0]
    try:
        if getattr(_local, "gpu", None) != gpu:
            target = cv2.dnn.DNN_TARGET_OPENCL if gpu else cv2.dnn.DNN_TARGET_CPU
            # Use the memory overload to avoid code-page dependent Windows paths.
            _local.net = cv2.FaceDetectorYN.create(
                "onnx",
                bytearray(model),
                bytearray(),
                size,
                review,
                0.3,
                1000,
                cv2.dnn.DNN_BACKEND_OPENCV,
                target,
            )
            _local.gpu = gpu
        _local.net.setInputSize(size)
        _local.net.setScoreThreshold(review)
        _, faces = _local.net.detect(frame)
        return faces
    except cv2.error:
        if not gpu:
            raise
        _gpu_failed.set()
        return _infer(frame, model, review, False)


def _checkpoint(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError()


def _auxiliary(frame, cancel):
    """Uncalibrated Haar positives may only keep an item for manual review."""
    if not hasattr(_local, "cascades"):
        classifiers = []
        for name in ("frontalface_default", "profileface"):
            xml = Path(cv2.data.haarcascades) / f"haarcascade_{name}.xml"
            storage = cv2.FileStorage(
                xml.read_text(encoding="utf8"), cv2.FILE_STORAGE_MEMORY | cv2.FILE_STORAGE_READ
            )
            classifier = cv2.CascadeClassifier()
            if not classifier.read(storage.getFirstTopLevelNode()):
                raise RuntimeError("辅助检测器读取失败")
            classifiers.append(classifier)
        _local.cascades = classifiers
    gray = cv2.equalizeHist(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
    for classifier, flip in zip([*_local.cascades, _local.cascades[-1]], [False, False, True]):
        _checkpoint(cancel)
        pixels = cv2.flip(gray, 1) if flip else gray
        for x, y, w, h in classifier.detectMultiScale(pixels, 1.12, 4, minSize=(26, 26)):
            yield (frame.shape[1] - x - w if flip else x, y, w, h, 0.0)


def _regions(image, scales, tiles):
    width, height = image.size
    for side in [640, 1280] if scales else [640]:
        scale = min(3.0, side / max(width, height))
        size = max(1, round(width * scale)), max(1, round(height * scale))
        pixels = image.resize(size, Image.Resampling.BILINEAR).convert("RGB")
        yield cv2.cvtColor(np.asarray(pixels), cv2.COLOR_RGB2BGR), (0, 0, width, height)
    if tiles and max(image.size) > 1200:

        def starts(length):
            # Evenly distribute tiles with at least 20% overlap.
            last = max(length - 960, 0)
            count = max(1, math.ceil(last / 768))
            return [round(i * last / count) for i in range(count + 1)] if last else [0]

        for y in starts(height):
            for x in starts(width):
                box = x, y, min(x + 960, width), min(y + 960, height)
                pixels = image.crop(box).convert("RGB")
                yield cv2.cvtColor(np.asarray(pixels), cv2.COLOR_RGB2BGR), box


def _boxes(rows, frame, turns, region, size):
    """Undo each CCW quarter-turn and map from resized crop to full image."""
    if rows is None:
        return []
    height, width = frame.shape[:2]
    left, top, right, bottom = region
    mapped = []
    for row in rows:
        x, y, w, h = map(float, row[:4])
        x, y, w, h = x / width, y / height, w / width, h / height
        for _ in range(turns):
            x, y, w, h = 1 - y - h, x, h, w
        w = min(1, x + w) - max(0, x)
        h = min(1, y + h) - max(0, y)
        if w > 0 and h > 0:
            mapped.append(
                [
                    (left + max(0, x) * (right - left)) / size[0],
                    (top + max(0, y) * (bottom - top)) / size[1],
                    w * (right - left) / size[0],
                    h * (bottom - top) / size[1],
                    float(row[-1]),
                ]
            )
    return mapped


def _diagonal_boxes(base, angle, model, review, gpu, cancel):
    """Bound each extra YuNet pass to 640², including the rotated corners."""
    _checkpoint(cancel)
    height, width = base.shape[:2]
    extent = math.ceil((width + height) / math.sqrt(2))
    side = min(640, extent)
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, side / extent)
    matrix[:, 2] += ((side - width) / 2, (side - height) / 2)
    frame = cv2.warpAffine(base, matrix, (side, side), borderValue=(128, 128, 128))
    # Avoid promoting weak responses to the artificial padding edges.
    rows = _infer(frame, model, max(review, 0.5), gpu and not _gpu_failed.is_set())
    _checkpoint(cancel)
    if rows is None:
        return []
    inverse = cv2.invertAffineTransform(matrix)
    mapped = []
    for row in rows:
        x, y, w, h = map(float, row[:4])
        cx, cy = inverse @ (x + w / 2, y + h / 2, 1)
        if 0 <= cx < width and 0 <= cy < height:
            # Axis-aligned envelope of the four inverse-transformed corners.
            dx, dy = abs(inverse[:, :2]) @ (w / 2, h / 2)
            mapped.append((cx - dx, cy - dy, 2 * dx, 2 * dy, row[-1]))
    return _boxes(mapped, base, 0, (0, 0, width, height), (width, height))


def _scan(image, options, cancel):
    from . import scrfd

    engine = options.get("engine", "auto")
    if engine not in ("auto", "yunet", "scrfd"):
        raise ValueError("未知人脸检测引擎")
    use_scrfd = engine != "yunet" and scrfd.info()["ready"]
    if engine == "scrfd" and not use_scrfd:
        raise RuntimeError("SCRFD 模型不可用，请先导入模型")
    mode = options.get("mode", "standard")
    rotate = mode != "quick"
    scales = tiles = mode in ("fine", "extreme")
    auxiliary = mode == "extreme"
    if mode == "custom":
        rotate = options.get("rotate", True)
        scales = options.get("scales", True)
        tiles = options.get("tiles", True)
        auxiliary = options.get("auxiliary", False)
    threshold = float(options.get("threshold", 0.72))
    review = min(float(options.get("review", 0.35)), threshold)
    if not (0 < review <= threshold <= 1):
        raise ValueError("人脸检测阈值必须在 0 到 1 之间")
    # Quick runs one network. In other modes YuNet double-checks uncertain
    # and negative SCRFD frames, since confidence scales vary between models.
    use_yunet = not use_scrfd or mode != "quick"
    model = _model()[1] if use_yunet else None
    if use_yunet and not model:
        raise RuntimeError("YuNet 模型缺失或校验失败，请在模型管理中重新下载或导入")
    _checkpoint(cancel)
    gpu = use_yunet and options.get("device", "auto") != "cpu" and _gpu()

    def passes(frame, index):
        # A 24 MP photo can span dozens of overlapping tiles. Reserve the
        # expensive SCRFD tile sweep for extreme and user-defined modes.
        if use_scrfd and (index == 0 or mode != "fine"):
            _checkpoint(cancel)
            yield scrfd.detect(frame, threshold=review)
        if use_yunet:
            _checkpoint(cancel)
            yield _infer(frame, model, review, gpu and not _gpu_failed.is_set())

    best = dict(status="none", score=0.0, boxes=[], error="")
    for index, (base, region) in enumerate(_regions(image, scales, tiles)):
        if index == 0:
            normal = base
        for turns in range(4 if rotate else 1):
            frame = np.ascontiguousarray(np.rot90(base, turns)) if turns else base
            for rows in passes(frame, index):
                _checkpoint(cancel)
                boxes = _boxes(rows, frame, turns, region, image.size)
                if boxes:
                    score = max(b[4] for b in boxes)
                    if score >= threshold:
                        return dict(status="face", score=score, boxes=boxes, error="")
                    if score > best["score"]:
                        best.update(status="maybe", score=score, boxes=boxes)
    if mode in ("fine", "extreme"):
        for angle in (45, -45):
            boxes = _diagonal_boxes(normal, angle, model, review, gpu, cancel)
            score = max((b[4] for b in boxes), default=0)
            if score >= threshold:
                return {"status": "face", "score": score, "boxes": boxes, "error": ""}
            if score > best["score"]:
                best.update(status="maybe", score=score, boxes=boxes)
    if auxiliary and not best["boxes"]:
        base, region = normal, (0, 0, *image.size)
        for turns in range(4 if rotate else 1):
            frame = np.ascontiguousarray(np.rot90(base, turns))
            boxes = _boxes(_auxiliary(frame, cancel), frame, turns, region, image.size)
            if boxes:
                best.update(status="maybe", boxes=boxes)
                break
    return best


def detect(path, options=None, *, cancel=None):
    """Return the strongest evidence. Every decoding/inference failure stays in place."""
    try:
        _checkpoint(cancel)
        with Image.open(path) as image:
            if image.width * image.height > 90_000_000:
                raise ValueError("图片超过 9000 万像素，为防止内存耗尽请手动检查")
            ImageOps.exif_transpose(image, in_place=True)
            _checkpoint(cancel)
            result = _scan(image, options or {}, cancel)
            _checkpoint(cancel)
            if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) > 1:
                # Never infer a multi-frame image is faceless from its first frame.
                if result["status"] == "none":
                    result["status"] = "maybe"
            return result
    except CancelledError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        return dict(status="error", score=0.0, boxes=[], error=f"图片读取失败：{exc}")
    except Exception as exc:
        return dict(status="error", score=0.0, boxes=[], error=f"检测失败：{exc}")
