"""Retain wheel license files, including third-party notices, in the portable build."""

import importlib.metadata
import shutil
import sys
from pathlib import Path

target = Path(sys.argv[1]) / "licenses"
target.mkdir(exist_ok=True)
for name in ("numpy", "Pillow", "pillow-heif", "opencv-python-headless", "onnxruntime"):
    dist = importlib.metadata.distribution(name)
    files = [f for f in dist.files if "license" in f.name.lower() or "copying" in f.name.lower()]
    if not files:
        raise RuntimeError(name)
    for i, f in enumerate(files):
        shutil.copyfile(dist.locate_file(f), target / f"{name}-{i}-{f.name}")
shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", target / "Python.txt")
