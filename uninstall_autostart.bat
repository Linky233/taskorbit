@echo off
set "SHORTCUT=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\TaskOrbit.lnk"

if exist "%SHORTCUT%" (
  del "%SHORTCUT%"
  echo TaskOrbit autostart removed.
) else (
  echo TaskOrbit autostart was not installed.
)

pause
