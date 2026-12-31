param([string]$ScrfdModel)
$ErrorActionPreference = "Stop"
if (!$env:GITHUB_ACTIONS -or !(Test-Path build/window/FaceKeeper.Window.exe)) {
    ./desktop/build.ps1
}
python -m PyInstaller --name FaceKeeper --onedir --windowed --noconfirm --clean `
  --icon facekeeper/web/icon.ico `
  --add-data "facekeeper/web:facekeeper/web" --add-data "facekeeper/models/yunet.onnx:facekeeper/models" `
  --add-data "facekeeper/models/LICENSE-YuNet.txt:facekeeper/models" --add-data "facekeeper/models/README.md:facekeeper/models" `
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
Copy-Item build/window -Recurse -Destination dist/FaceKeeper/_internal/facekeeper/window
$checkArgs = "--self-test tests/fixtures/astronaut.png"
$archive = "dist/FaceKeeper-win64.zip"
if ($ScrfdModel) {
    $expected = python -c "from facekeeper.scrfd import MODEL_SHA256; print(MODEL_SHA256)"
    if ($LASTEXITCODE -or (Get-FileHash -LiteralPath $ScrfdModel -Algorithm SHA256).Hash -ne $expected) {
        throw "Expected the verified SCRFD-10G detector det_10g.onnx"
    }
    Copy-Item -LiteralPath $ScrfdModel -Destination dist/FaceKeeper/_internal/facekeeper/models/det_10g.onnx
    $checkArgs += " --expect-scrfd"
    $archive = "dist/FaceKeeper-win64-SCRFD.zip"
}
$run = Start-Process dist/FaceKeeper/FaceKeeper.exe -ArgumentList $checkArgs -PassThru
if (!$run.WaitForExit(90000) -or $run.ExitCode -ne 0) {
    if (Test-Path self-test-error.txt) { Get-Content self-test-error.txt }
    throw "Packaged inference check failed"
}
Compress-Archive -Path dist/FaceKeeper -DestinationPath $archive -CompressionLevel Optimal -Force
$sum = (Get-FileHash $archive -Algorithm SHA256).Hash.ToLower()
"$sum  $(Split-Path -Leaf $archive)" | Set-Content "$archive.sha256" -Encoding ascii
Get-Item $archive
