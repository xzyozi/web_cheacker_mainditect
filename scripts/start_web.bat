@echo off
call "%~dp0_win_common.bat" web %*
exit /b %ERRORLEVEL%
