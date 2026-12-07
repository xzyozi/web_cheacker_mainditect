@echo off
call "%~dp0_win_common.bat" admin %*
exit /b %ERRORLEVEL%
