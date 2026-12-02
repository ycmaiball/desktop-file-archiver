@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 启动开发模式（需先安装依赖：py -m pip install -r requirements.txt）
py main.py
pause
