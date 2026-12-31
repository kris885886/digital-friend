@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv" (
    echo 正在创建专属 Python 环境...
    python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
echo ============================================
echo   你的数字朋友已启动！
echo   打开浏览器访问: http://127.0.0.1:8000
echo ============================================
python app.py
pause
