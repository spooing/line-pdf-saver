@echo off
chcp 65001 > nul
cd /d "%~dp0"
rem Use the bundled portable Python if present (installed package), otherwise the system one
set PY=python
if exist "%~dp0python\python.exe" set PY="%~dp0python\python.exe"
%PY% line_pdf_saver.py
pause
