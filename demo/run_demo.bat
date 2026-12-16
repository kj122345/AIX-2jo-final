@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 찾아핑 시연 서버를 켭니다. 브라우저에서 http://127.0.0.1:8000 을 여세요. (끄기: 이 창 닫기)
start "" http://127.0.0.1:8000
.venv\Scripts\python app.py
pause
