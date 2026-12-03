@echo off
call "%~dp0_win_common.bat" migrate %*
exit /b %ERRORLEVEL%
