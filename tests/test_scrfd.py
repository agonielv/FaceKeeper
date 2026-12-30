"""Offline tests use only local model files. Never modify installed weights."""

import os
import shutil
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest

from facekeeper import scrfd
from facekeeper.detect import detect


@pytest.fixture(autouse=True)
def isolated_bundle(tmp_path, monkeypatch):
    """Isolate even tests that deliberately corrupt a model after inference."""
    original = scrfd.BUNDLED
    monkeypatch.setenv("FACEKEEPER_HOME", str(tmp_path / "用户目录"))
    monkeypatch.setattr(scrfd, "BUNDLED", tmp_path / "程序" / scrfd.FILENAME)
    return original


@pytest.fixture
def bundled_model(isolated_bundle):
    scrfd.BUNDLED.parent.mkdir()
    if isolated_bundle.is_file():
        shutil.copyfile(isolated_bundle, scrfd.BUNDLED)
    elif os.getenv("SCRFD_TEST_MODEL"):
        # The input may be either the official ZIP or the bare ONNX weights.
        imported = scrfd.import_model(os.environ["SCRFD_TEST_MODEL"])
        Path(imported["path"]).replace(scrfd.BUNDLED)
    else:
        pytest.skip("需自行提供有权使用的 SCRFD 模型")
    return scrfd.BUNDLED


def test_offline_auto_discovery(bundled_model, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("检测内置模型不应联网")

    monkeypatch.setattr(urllib.request, "urlopen", offline)
    info = scrfd.info()
    assert info["ready"] and info["bundled"]
    assert Path(info["path"]) == bundled_model

    # Real quick-mode score distinguishes SCRFD from YuNet (~0.94).
    portrait = Path(__file__).parent / "fixtures" / "astronaut.png"
    result = detect(portrait, {"engine": "auto", "mode": "quick"})
    assert result["status"] == "face", result
    assert result["score"] == pytest.approx(0.83, abs=0.02)


def test_bundle_priority_and_integrity(bundled_model):
    user_model = Path(os.environ["FACEKEEPER_HOME"]) / "models" / scrfd.FILENAME
    user_model.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(bundled_model, user_model)
    assert Path(scrfd.info()["path"]) == bundled_model

    # Same file size, different SHA-256. A cached successful load must not
    # make later invalid weights usable.
    damaged = bundled_model.with_suffix(".bad")
    damaged.write_bytes(bytes(scrfd.MODEL_SIZE))
    damaged.replace(bundled_model)
    info = scrfd.info()
    assert info["ready"] and not info["bundled"]
    assert Path(info["path"]) == user_model

    user_model.unlink()
    assert not scrfd.info()["ready"]
    with pytest.raises(RuntimeError):
        scrfd.detect(np.zeros((320, 320, 3), np.uint8))


def test_invalid_model_cannot_be_used(tmp_path, monkeypatch):
    monkeypatch.setenv("FACEKEEPER_HOME", str(tmp_path))
    bad = tmp_path / "det_10g.onnx"
    bad.write_bytes(b"wrong model")
    with pytest.raises(ValueError):
        scrfd.import_model(bad)
    assert not scrfd.info()["ready"]
    with pytest.raises(RuntimeError):
        scrfd.detect(np.zeros((320, 320, 3), np.uint8))


@pytest.mark.skipif(not os.getenv("SCRFD_TEST_MODEL"), reason="需自行提供有权使用的 SCRFD 模型")
def test_verified_inference(tmp_path, monkeypatch):
    monkeypatch.setenv("FACEKEEPER_HOME", str(tmp_path / "模型目录"))
    assert scrfd.import_model(os.environ["SCRFD_TEST_MODEL"])["ready"]
    image = Path(__file__).parent / "fixtures" / "astronaut.png"
    frame = cv2.imdecode(np.frombuffer(image.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    padded = np.zeros((551, 807, 3), np.uint8)
    assert scrfd.detect(padded) == []
    padded[15:527, 120:632] = frame
    boxes = scrfd.detect(padded)
    assert any(x < 343 < x + w and y < 132 < y + h and score > 0.7 for x, y, w, h, score in boxes)
    # Regression: 640-square portrait confidence measured with the reference
    # ONNX Runtime CPU provider. Some DNN backends lose faces on this graph.
    square = cv2.resize(frame, (640, 640))
    assert scrfd.detect(square)[0][4] == pytest.approx(0.83043, abs=0.015)
    Path(scrfd.info()["path"]).write_bytes(b"tampered")
    assert not scrfd.info()["ready"]
    with pytest.raises(RuntimeError):
        scrfd.detect(padded)
