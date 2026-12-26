@echo off
chcp 65001 >nul
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
if "%~1"=="" (set "TARGET_DIR=%ROOT%") else (set "TARGET_DIR=%~1")
set "PYTHON_BIN=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PYTHON_BIN%" set "PYTHON_BIN=python"
cd /d "%ROOT%"
echo ========================================================
echo   AuroraDesktop 一键重新打包并热替换脚本 (onedir 模式)
echo ========================================================
echo [1/3] 正在编译新版本到临时目录 build\dist\AuroraDesktop ...
"%PYTHON_BIN%" -m PyInstaller ^
    --noconfirm ^
    --onedir ^
    --contents-directory "_internal" ^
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
    --exclude-module "PySide6.QtSvg" ^
    --exclude-module "PySide6.QtSvgWidgets" ^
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

echo [2/3] 正在关闭旧版进程、同步 AuroraDesktop.exe 与 _internal 到 %TARGET_DIR% ...
taskkill /F /IM AuroraDesktop.exe >nul 2>&1
timeout /t 1 /nobreak >nul
if not exist "%TARGET_DIR%" mkdir "%TARGET_DIR%"
copy /Y "%ROOT%\build\dist\AuroraDesktop\AuroraDesktop.exe" "%TARGET_DIR%\AuroraDesktop.exe" >nul
if errorlevel 1 (
    echo [错误] 复制 AuroraDesktop.exe 失败！
    pause
    exit /b 1
)
robocopy "%ROOT%\build\dist\AuroraDesktop\_internal" "%TARGET_DIR%\_internal" /MIR /R:1 /W:1 /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (
    echo [警告] 部分运行库文件被系统占用跳过，继续启动最新版...
)
rmdir /S /Q "%ROOT%\build" >nul 2>&1

echo [3/3] 正在启动最新版 AuroraDesktop.exe ...
start "" /D "%TARGET_DIR%" "%TARGET_DIR%\AuroraDesktop.exe"
echo [完成] 热更新成功！
timeout /t 2 >nul
