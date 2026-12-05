@echo off
REM Start the ComfyUI -> OpenAI compatible bridge without a console window.
setlocal
set "ROOT=%~dp0.."
set "LOG=%ROOT%\outputs\_harness\bridge.log"
if not exist "%ROOT%\outputs\_harness" mkdir "%ROOT%\outputs\_harness"
start "" /B "%ROOT%\.venv\Scripts\pythonw.exe" "%ROOT%\tools\comfy_bridge.py" >> "%LOG%" 2>&1
echo Bridge starting on http://127.0.0.1:8190 (log: %LOG%)
endlocal
