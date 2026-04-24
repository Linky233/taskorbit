@echo off
cd /d "%~dp0"

set "REQ_HASH="
for /f "tokens=1" %%H in ('certutil -hashfile requirements.txt SHA256 ^| findstr /R "^[0-9A-Fa-f][0-9A-Fa-f]"') do (
  if not defined REQ_HASH set "REQ_HASH=%%H"
)

set "INSTALLED_HASH="
if exist ".taskorbit-deps" set /p INSTALLED_HASH=<".taskorbit-deps"

if not "%REQ_HASH%"=="%INSTALLED_HASH%" (
  echo Installing dependencies...
  pip install -r requirements.txt
  if errorlevel 1 (
    pause
    exit /b 1
  )
  echo %REQ_HASH%>".taskorbit-deps"
)

python app.py
pause
