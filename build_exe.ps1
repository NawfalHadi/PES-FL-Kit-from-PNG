# Rebuild standalone KitserverManager.exe (Windows x64)
# Prerequisites: pip install pillow pyinstaller
# Make sure tools/texconv.exe, tools/FtexTool.exe, and tools/ICSharpCode.SharpZipLib.dll exist.

$ErrorActionPreference = "Stop"

py -3.12 -m py_compile kitserver_manager.py

py -3.12 -m PyInstaller `
  --noconfirm `
  --clean `
  --onefile `
  --windowed `
  --name KitserverManager `
  --icon assets\app_icon.ico `
  --exclude-module numpy `
  --exclude-module pygame `
  --exclude-module docutils `
  --exclude-module pygments `
  --add-data "tools\texconv.exe;tools" `
  --add-data "tools\FtexTool.exe;tools" `
  --add-data "tools\ICSharpCode.SharpZipLib.dll;tools" `
  --add-data "tools\FtexTool.exe.config;tools" `
  --add-data "assets\app_icon.ico;assets" `
  kitserver_manager.py

Write-Host "Build finished: dist\KitserverManager.exe" -ForegroundColor Green
