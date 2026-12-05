@echo off
REM ============================================================
REM  Easel web (headless). Started via WMI so it is detached
REM  from the agent shell's job object and survives the end of
REM  the session. ASCII only.
REM ============================================================
cd /d "D:\workspace\projects\Easel"
set "EASEL_PORT=7860"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
REM Unbuffered stdout: otherwise the startup banner and any print() stay in an
REM 8KB block buffer and the log looks frozen while the server is healthy.
set "PYTHONUNBUFFERED=1"
set "PATH=D:\workspace\projects\Easel\.venv\Scripts;%PATH%"
if not exist "D:\workspace\projects\Easel\logs" mkdir "D:\workspace\projects\Easel\logs"
".venv\Scripts\python.exe" web\app.py >> "logs\web-boot.log" 2>&1
