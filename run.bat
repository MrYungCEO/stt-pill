@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [stt-pill] creating venv...
    py -3 -m venv .venv || python -m venv .venv
    call ".venv\Scripts\activate.bat"
    python -m pip install --upgrade pip
    pip install -e .
) else (
    call ".venv\Scripts\activate.bat"
)
pythonw -m stt_pill.main
endlocal
