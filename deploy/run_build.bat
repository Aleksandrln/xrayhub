@echo off
rem Сборка из любого каталога: build\ и dist\ — в корне репозитория.
rem pip install -r requirements-build.txt
pyinstaller --noconfirm xrayhub.spec
if errorlevel 1 pause
