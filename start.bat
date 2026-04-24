@echo off
cd /d "%~dp0"

if /i not "%~1"=="--hidden" (
  powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Start-Process -FilePath $env:ComSpec -ArgumentList '/c', '\"%~f0\" --hidden' -WorkingDirectory '%~dp0' -WindowStyle Hidden"
  exit /b
)

if not exist "data" mkdir "data"
set "STARTUP_LOG=data\startup.log"

set "REQ_HASH="
for /f "tokens=1" %%H in ('certutil -hashfile requirements.txt SHA256 ^| findstr /R "^[0-9A-Fa-f][0-9A-Fa-f]"') do (
  if not defined REQ_HASH set "REQ_HASH=%%H"
)

set "INSTALLED_HASH="
if exist ".taskorbit-deps" set /p INSTALLED_HASH=<".taskorbit-deps"

if not "%REQ_HASH%"=="%INSTALLED_HASH%" (
  echo [%date% %time%] Installing dependencies...>>"%STARTUP_LOG%"
  pip install -r requirements.txt >>"%STARTUP_LOG%" 2>&1
  if errorlevel 1 (
    echo [%date% %time%] Dependency installation failed.>>"%STARTUP_LOG%"
    exit /b 1
  )
  echo %REQ_HASH%>".taskorbit-deps"
)

set "PYTHON_CMD=pythonw"
where pythonw >nul 2>&1
if errorlevel 1 set "PYTHON_CMD=python"

echo [%date% %time%] Starting TaskOrbit with %PYTHON_CMD%...>>"%STARTUP_LOG%"
%PYTHON_CMD% app.py >>"%STARTUP_LOG%" 2>&1
