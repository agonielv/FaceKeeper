"""Optional local test. No model is downloaded or redistributed."""
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from facekeeper import scrfd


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
    assert any(x < 343 < x + w and y < 132 < y + h and score > .7
               for x, y, w, h, score in boxes)
    # Regression: 640-square portrait confidence measured with the reference
    # ONNX Runtime CPU provider. Some DNN backends lose faces on this graph.
    square = cv2.resize(frame, (640, 640))
    assert scrfd.detect(square)[0][4] == pytest.approx(.83043, abs=.015)
    Path(scrfd.info()["path"]).write_bytes(b"tampered")
    assert not scrfd.info()["ready"]
    with pytest.raises(RuntimeError):
        scrfd.detect(padded)
