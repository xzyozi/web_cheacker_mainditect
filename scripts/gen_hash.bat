@echo off
call "%~dp0_win_common.bat" gen-hash %*
exit /b %ERRORLEVEL%
