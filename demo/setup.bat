@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/4] Python 3.11 가상환경 만들기
py -3.11 -m venv .venv 2>nul || python -m venv .venv
.venv\Scripts\python -c "import sys; assert sys.version_info[:2]==(3,11), sys.version"
if errorlevel 1 (
  echo Python 3.11 이 필요합니다. https://www.python.org/downloads/release/python-3114/ 에서 설치한 뒤 .venv 폴더를 지우고 다시 실행하세요.
  pause
  exit /b 1
)
.venv\Scripts\python -m pip install --upgrade pip
echo [2/4] torch (CPU)
.venv\Scripts\python -m pip install torch==2.13.0 --index-url https://download.pytorch.org/whl/cpu
echo [3/4] paddlepaddle (CPU)
.venv\Scripts\python -m pip install paddlepaddle==3.3.0 -i https://www.paddlepaddle.org.cn/packages/stable/cpu/
echo [4/4] 나머지 패키지
.venv\Scripts\python -m pip install -r requirements.txt
echo OCR 모델 복사 (영문 경로 필요)
xcopy /E /I /Y /Q "models\pdxcache" "C:\Users\Public\pdxcache" >nul
echo.
echo 설치 끝. 이제 run_demo.bat 을 실행하세요.
pause
