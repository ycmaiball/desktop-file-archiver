@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   桌面文件智能归档管家 - 一键打包
echo ============================================
echo [1/3] 安装依赖...
py -m pip install -r requirements.txt
py -m pip install pyinstaller
echo [2/3] 开始打包（首次较慢，请耐心等待）...
py build_exe.py
if errorlevel 1 (
    echo 打包失败，请查看上方日志。
    pause
    exit /b 1
)
echo [3/3] 完成！可执行文件位于 dist\桌面文件智能归档管家.exe
pause
