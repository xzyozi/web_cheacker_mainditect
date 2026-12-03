@echo off
call "%~dp0_win_common.bat" scan %*
exit /b %ERRORLEVEL%
