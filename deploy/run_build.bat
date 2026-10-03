@echo off
rem Сборка из любого каталога: build\ и dist\ — в корне репозитория.
cd /d "%~dp0.." || exit /b 1
rem pip install -r requirements-build.txt
pyinstaller --noconfirm deploy\xrayhub.spec
if errorlevel 1 pause
