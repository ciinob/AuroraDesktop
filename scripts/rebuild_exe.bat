@echo off
chcp 65001 >nul
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"
echo ========================================================
echo   AuroraDesktop 一键重新打包并热替换脚本
echo ========================================================
echo [1/3] 正在编译新版本到临时目录 build\dist ...
python -m PyInstaller ^
    --noconfirm ^
    --onefile ^
    --windowed ^
    --name "AuroraDesktop" ^
    --distpath "%ROOT%\build\dist" ^
    --workpath "%ROOT%\build\pyi" ^
    --specpath "%ROOT%\build\pyi" ^
    --icon "%ROOT%\assets\aurora.ico" ^
    --add-data "%ROOT%\assets;assets" ^
    --paths "%ROOT%\src" ^
    --hidden-import "win32com.client" ^
    --hidden-import "pythoncom" ^
    --hidden-import "pywintypes" ^
    --collect-submodules "winrt" ^
    --collect-binaries "winrt" ^
    --exclude-module "PySide6.QtWebEngineCore" ^
    --exclude-module "PySide6.QtWebEngineWidgets" ^
    --exclude-module "PySide6.QtQml" ^
    --exclude-module "PySide6.QtQuick" ^
    --exclude-module "PySide6.QtPdf" ^
    --exclude-module "PySide6.QtMultimedia" ^
    --exclude-module "PySide6.QtNetwork" ^
    --exclude-module "PySide6.QtSvg" ^
    --exclude-module "PySide6.QtSvgWidgets" ^
    --exclude-module "PySide6.QtOpenGL" ^
    --exclude-module "PySide6.QtOpenGLWidgets" ^
    --exclude-module "PySide6.QtSql" ^
    --exclude-module "PySide6.QtDBus" ^
    --exclude-module "PySide6.QtTest" ^
    --exclude-module "PySide6.QtPrintSupport" ^
    --exclude-module "PySide6.QtConcurrent" ^
    --exclude-module "PySide6.QtXml" ^
    --exclude-module "PIL" ^
    --exclude-module "fontTools" ^
    --exclude-module "brotli" ^
    --exclude-module "tkinter" ^
    --exclude-module "unittest" ^
    "%ROOT%\src\main.py"

if errorlevel 1 (
    echo [错误] 编译失败，请检查上方报错信息！
    pause
    exit /b 1
)

echo [2/3] 正在关闭旧版进程、更新 AuroraDesktop.exe 并清理构建缓存 ...
taskkill /F /IM AuroraDesktop.exe /T >nul 2>&1
timeout /t 1 /nobreak >nul
copy /Y "%ROOT%\build\dist\AuroraDesktop.exe" "%ROOT%\AuroraDesktop.exe" >nul
rmdir /S /Q "%ROOT%\build" >nul 2>&1

echo [3/3] 正在启动最新版 AuroraDesktop.exe ...
start "" "%ROOT%\AuroraDesktop.exe"
echo [完成] 热更新成功！
timeout /t 2 >nul
