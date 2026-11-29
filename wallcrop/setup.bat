@echo off
rem One-time setup: Python environment, libraries, and the upscaling models.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto failed
echo.
echo Installing PyTorch (CUDA 12.6 build, about 2.5 GB). Skip with Ctrl+C if upscaling is not needed.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check torch --index-url https://download.pytorch.org/whl/cu126 || goto failed
echo.
echo Fetching the upscaling models (about 520 MB download).
".venv\Scripts\python.exe" get_models.py || goto failed
echo.
echo Done. Run start.bat.
pause
exit /b 0
:failed
echo.
echo Setup did not finish. See the message above.
pause
exit /b 1
