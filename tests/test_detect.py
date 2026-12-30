"""All detection tests actually run YuNet against real pixels."""

import os
from pathlib import Path

import pytest
from PIL import Image

from facekeeper.detect import detect, import_model, model_info

PORTRAIT = Path(__file__).parent / "fixtures" / "astronaut.png"


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_rotation_and_box_mapping(tmp_path, angle):
    path = tmp_path / "照片 [一].jpg"
    image = Image.new("RGB", (820, 576))
    image.paste(Image.open(PORTRAIT), (100, 16))
    image.rotate(angle, expand=True).save(path, quality=93)
    original = path.read_bytes()
    result = detect(str(path), {"mode": "standard"})
    assert result["status"] == "face", result
    x, y = 323 / 820, 133 / 576
    for _ in range(angle // 90):
        x, y = y, 1 - x
    assert any(bx < x < bx + w and by < y < by + h and s > 0.7 for bx, by, w, h, s in result["boxes"]), (
        result
    )
    assert path.read_bytes() == original


def test_exif_and_low_confidence(tmp_path):
    path = tmp_path / "exif.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.open(PORTRAIT).rotate(90).save(path, exif=exif)
    result = detect(path, {"mode": "quick", "threshold": 0.995})
    assert result["status"] == "maybe", result
    x, y, w, h, _ = result["boxes"][0]
    assert x < 0.43 < x + w and y < 0.23 < y + h


def test_tiny_face_tiling(tmp_path):
    path = tmp_path / "small.webp"
    image = Image.new("RGB", (3600, 2200))
    image.paste(Image.open(PORTRAIT).resize((116, 116)), (2196, 1340))
    image.save(path, lossless=True)
    result = detect(path, {"mode": "fine"})
    assert result["status"] in ("face", "maybe"), result
    assert any(x < 0.624 < x + w and y < 0.621 < y + h for x, y, w, h, _ in result["boxes"])


def test_no_face_and_corrupt(tmp_path):
    path = tmp_path / "negative.png"
    Image.new("RGB", (488, 357), "navy").save(path)
    assert detect(path, {"mode": "extreme"})["status"] == "none"
    path.write_bytes(b"not an image")
    result = detect(path, {})
    assert result["status"] == "error"
    assert result["error"]


def test_import_integrity(tmp_path, monkeypatch):
    monkeypatch.setenv("FACEKEEPER_HOME", str(tmp_path))
    original = model_info()
    assert original["ready"]
    assert import_model(original["path"])["ready"]
    bad = tmp_path / "bad.onnx"
    bad.write_bytes(b"invalid")
    with pytest.raises(ValueError):
        import_model(bad)
    assert model_info()["ready"]


def test_explicit_unavailable_engine_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr("facekeeper.scrfd.BUNDLED", tmp_path / "not-bundled.onnx")
    monkeypatch.setenv("FACEKEEPER_HOME", str(tmp_path))
    negative = tmp_path / "negative.png"
    Image.new("RGB", (192, 128), "white").save(negative)
    result = detect(negative, {"engine": "scrfd"})
    assert result["status"] == "error", result
    assert "SCRFD" in result["error"]


@pytest.mark.parametrize("extension", ["jpg", "png", "bmp", "tiff", "webp", "heic", "avif"])
def test_common_formats(tmp_path, extension):
    path = tmp_path / f"格式.{extension}"
    with Image.open(PORTRAIT) as image:
        image.save(path)
    result = detect(path, {"engine": "yunet", "mode": "quick", "device": "cpu"})
    assert result["status"] == "face", result


def test_multiframe_never_no_face_from_first_frame(tmp_path):
    path = tmp_path / "multiple.tiff"
    with Image.open(PORTRAIT) as portrait:
        black = Image.new("RGB", portrait.size)
        black.save(path, save_all=True, append_images=[portrait])
    assert detect(path, {"mode": "quick"})["status"] == "maybe"


@pytest.mark.skipif(not os.getenv("SCRFD_TEST_MODEL"), reason="需自行提供有权使用的 SCRFD 模型")
def test_scrfd_with_yunet_recheck(tmp_path, monkeypatch):
    from facekeeper import scrfd

    monkeypatch.setenv("FACEKEEPER_HOME", str(tmp_path))
    scrfd.import_model(os.environ["SCRFD_TEST_MODEL"])
    result = detect(PORTRAIT, {"mode": "standard", "engine": "scrfd"})
    assert result["status"] == "face", result
    assert any(x < 0.43 < x + w and y < 0.23 < y + h for x, y, w, h, _ in result["boxes"])


@pytest.mark.parametrize("angle", [-45, 45])
def test_diagonal_recheck_on_distant_face(tmp_path, angle):
    path = tmp_path / "倾斜人像.png"
    backdrop = "#c9ab88"
    with Image.open(PORTRAIT) as portrait:
        patch = portrait.resize((75, 75)).rotate(
            angle, Image.Resampling.BILINEAR, expand=True, fillcolor=backdrop
        )
    image = Image.new("RGB", (640, 436), backdrop)
    image.paste(patch, (244 - patch.width // 2, 220 - patch.height // 2))
    image.save(path)

    options = {"mode": "fine", "engine": "yunet", "device": "cpu"}
    result = detect(path, options)
    assert result["status"] == "face", result
    # Higher review cutoffs must still allow the strong diagonal detection.
    if angle == 45:
        assert detect(path, {**options, "review": 0.65})["status"] == "face"
        assert detect(path, {**options, "threshold": 0.95})["status"] == "maybe"
    # Project the astronaut's face centre through the fixture's rotation.
    cx, cy = (227, 210) if angle > 0 else (255, 202)
    assert any(
        0 <= x < cx / 640 < x + w <= 1 and 0 <= y < cy / 436 < y + h <= 1
        for x, y, w, h, _ in result["boxes"]
    ), result
