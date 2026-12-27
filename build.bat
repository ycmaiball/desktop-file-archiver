@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" build_exe.py
if errorlevel 1 goto failed
if not defined WIX goto portable
".venv\Scripts\python.exe" installer\build_msi.py
if errorlevel 1 goto failed
echo MSI: dist\desktop-file-archiver.msi
:portable
echo EXE: dist\desktop-file-archiver.exe
pause
exit /b 0
:failed
echo Build failed. Check Python 3.12 x64 and the log above.
pause
exit /b 1
