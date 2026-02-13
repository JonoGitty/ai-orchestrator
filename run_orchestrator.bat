@echo off
setlocal
cd /d "%~dp0"

set "VENV_PY=.venv\Scripts\python.exe"
set "PY=python"
REM Fallback to Python launcher if python.exe not found
where python >nul 2>&1 || set "PY=py -3"

if exist "%VENV_PY%" (
  set "PY=%VENV_PY%"
) else (
  echo [AI-Orchestrator] No venv detected. Running setup...
  %PY% setup.py --skip-key-setup --system-deps --ui-deps --yes
  if errorlevel 1 goto :fail
  if exist "%VENV_PY%" set "PY=%VENV_PY%"
)

echo [AI-Orchestrator] Launching orchestrator...
set "EXTRA=--classic"
for /f "usebackq delims=" %%A in (`echo %* ^| findstr /i /c:"--hummingbird" /c:"--classic"`) do set "EXTRA="
%PY% orchestrator.py %EXTRA% %*
if errorlevel 1 goto :fail

endlocal & exit /b 0

:fail
echo.
echo Launch failed. Check the error above.
pause
endlocal & exit /b 1
