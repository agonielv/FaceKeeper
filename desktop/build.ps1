# Build the small WebView2 window using Windows' .NET Framework compiler.
$ErrorActionPreference = 'Stop'
$dir = Join-Path $PWD 'build\webview2'
$bin = Join-Path $PWD 'build\window'
$pkg = Join-Path $dir 'webview2.zip'
New-Item -ItemType Directory -Force $dir,$bin | Out-Null
if (!(Test-Path $pkg)) {
    Invoke-WebRequest 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.2903.40/microsoft.web.webview2.1.0.2903.40.nupkg' -OutFile $pkg
}
if ((Get-FileHash $pkg -Algorithm SHA256).Hash -ne 'ef128016dd1e51c59178c827ed5b8aa3322c57afa8675d930f8109505542ad74') {
    throw 'Invalid WebView2 SDK archive'
}
Expand-Archive -LiteralPath $pkg -DestinationPath $dir -Force
Copy-Item "$dir/lib/net462/Microsoft.Web.WebView2.Core.dll","$dir/lib/net462/Microsoft.Web.WebView2.WinForms.dll","$dir/runtimes/win-x64/native/WebView2Loader.dll" -Destination $bin
Copy-Item "$dir/LICENSE.txt","$dir/NOTICE.txt" -Destination $bin
$csc = "$env:WINDIR/Microsoft.NET/Framework64/v4.0.30319/csc.exe"
$source = (Resolve-Path -LiteralPath "$PSScriptRoot\Window.cs").Path
$icon = (Resolve-Path -LiteralPath "$PSScriptRoot\..\facekeeper\web\icon.ico").Path
& $csc /nologo /target:winexe /platform:x64 /codepage:65001 "/win32icon:$icon" "/out:$bin\FaceKeeper.Window.exe" `
    /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
    "/reference:$bin\Microsoft.Web.WebView2.Core.dll" "/reference:$bin\Microsoft.Web.WebView2.WinForms.dll" `
    "$source" 2>&1 | Tee-Object -Variable compiler
if ($LASTEXITCODE) {
    $compiler | ForEach-Object { Write-Host "::error::$_" }
    throw 'Failed to build the WebView2 host'
}
