@echo off
setlocal
for %%I in ("%~dp0..") do set "WCM_ROOT_DIR=%%~fI"
cd /d "%WCM_ROOT_DIR%"
if errorlevel 1 exit /b 1

if exist "%WCM_ROOT_DIR%\.venv\Scripts\python.exe" (
  "%WCM_ROOT_DIR%\.venv\Scripts\python.exe" "%WCM_ROOT_DIR%\scripts\_launcher.py" %*
  goto :done
)
where uv >nul 2>&1
if not errorlevel 1 (
  uv run python "%WCM_ROOT_DIR%\scripts\_launcher.py" %*
  goto :done
)
where python >nul 2>&1
if not errorlevel 1 (
  python "%WCM_ROOT_DIR%\scripts\_launcher.py" %*
  goto :done
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3 "%WCM_ROOT_DIR%\scripts\_launcher.py" %*
  goto :done
)
echo ERROR: Python runtime (.venv, uv, python, or py) was not found. >&2
exit /b 127

:done
set "_EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %_EXIT_CODE%
