@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto novenv
start "" ".venv\Scripts\pythonw.exe" wallcrop.py %*
exit /b 0
:novenv
echo .venv not found. Run setup.bat first.
pause
exit /b 1
