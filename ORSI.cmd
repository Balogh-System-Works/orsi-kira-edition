@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
if exist "runtime\READY.txt" goto start
echo O.R.S.I. Kira edition is not set up in this folder yet.
echo It downloads about 3.2 GB from GitHub, PyPI and Hugging Face. Keep 6 GB free.
choice /c YN /m "Download now"
if errorlevel 2 exit /b 0
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "packaging\build.ps1"
if errorlevel 1 goto failed
:start
start "O.R.S.I." "runtime\python\pythonw.exe" -I -B -X utf8 -m app.main
exit /b 0
:failed
echo Setup did not finish. Nothing outside this folder was changed. You can start it again.
pause
exit /b 1
