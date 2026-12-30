$ErrorActionPreference = "Stop"
python -m PyInstaller --name FaceKeeper --onedir --windowed --noconfirm --clean `
  --icon facekeeper/web/icon.ico `
  --add-data "facekeeper/web:facekeeper/web" --add-data "facekeeper/models:facekeeper/models" `
  --collect-binaries onnxruntime --collect-data cv2 --collect-all pillow_heif --exclude-module matplotlib --exclude-module scipy `
  --exclude-module sympy --exclude-module pytest --exclude-module IPython launcher.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }
# Video codec binaries are unused. Only two face cascades are needed.
Get-ChildItem dist/FaceKeeper/_internal -Recurse -File -Filter 'opencv_videoio_ffmpeg*.dll' | Remove-Item
Get-ChildItem dist/FaceKeeper/_internal/cv2/data -Filter '*.xml' |
  Where-Object { $_.Name -notin @('haarcascade_frontalface_default.xml','haarcascade_profileface.xml') } | Remove-Item
Copy-Item README.md dist/FaceKeeper/
Copy-Item THIRD_PARTY.md dist/FaceKeeper/
python tools/licenses.py dist/FaceKeeper
if ($LASTEXITCODE) { throw "Missing license" }
$run = Start-Process dist/FaceKeeper/FaceKeeper.exe -ArgumentList "--self-test tests/fixtures/astronaut.png" -PassThru
if (!$run.WaitForExit(90000) -or $run.ExitCode -ne 0) {
    if (Test-Path self-test-error.txt) { Get-Content self-test-error.txt }
    throw "Packaged inference check failed"
}
$archive = "dist/FaceKeeper-win64.zip"
Compress-Archive -Path dist/FaceKeeper -DestinationPath $archive -CompressionLevel Optimal -Force
$sum = (Get-FileHash $archive -Algorithm SHA256).Hash.ToLower()
"$sum  FaceKeeper-win64.zip" | Set-Content "$archive.sha256" -Encoding ascii
Get-Item $archive
