@echo off
"%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -B "%~dp0desktop.py"
if errorlevel 1 pause
