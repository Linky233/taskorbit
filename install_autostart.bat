@echo off
cd /d "%~dp0"

set "SHORTCUT=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\TaskOrbit.lnk"
set "LAUNCHER=%~dp0launch_hidden.vbs"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$shell = New-Object -ComObject WScript.Shell; " ^
  "$shortcut = $shell.CreateShortcut('%SHORTCUT%'); " ^
  "$shortcut.TargetPath = 'wscript.exe'; " ^
  "$shortcut.Arguments = '\""%LAUNCHER%\""'; " ^
  "$shortcut.WorkingDirectory = '%~dp0'; " ^
  "$shortcut.IconLocation = '%~dp0assets\taskorbit-icon.ico'; " ^
  "$shortcut.Save()"

if errorlevel 1 (
  echo Failed to install TaskOrbit autostart.
  pause
  exit /b 1
)

echo TaskOrbit autostart installed.
pause
