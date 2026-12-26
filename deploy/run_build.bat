@echo off
rem Сборка из любого каталога: build\ и dist\ — в deploy\.
rem pip install -r requirements-build.txt; Go 1.25+ (go.dev/dl) - router\build.bat
rem --noconfirm удаляет dist\XrayHub целиком: состояние xray_config на время сборки переносится в dist\xray_config.
setlocal
chcp 65001 >nul
pushd "%~dp0"
call ..\router\build.bat || goto quit
set "CFG=dist\XrayHub\xray_config"
set "KEEP=dist\xray_config"
if exist "%CFG%\" (
    if exist "%KEEP%\" (
        echo Есть и %CFG%, и %KEEP% от прерванной сборки: оставьте один и запустите снова.
        goto fail
    )
    move "%CFG%" "%KEEP%" >nul || goto fail
)
pyinstaller --noconfirm config\xrayhub.spec
set "ERR=%errorlevel%"
rem Ядра (config\cores.toml) — в dist\XrayHub\bin; архивы — из кэша build\cores, нет — с GitHub.
rem LICENSE.txt рядом с exe: GPL требует текст лицензии вместе с программой; его открывает «О программе».
if "%ERR%"=="0" (
    echo.
    echo Ядра и лицензии в dist\XrayHub...
)
if "%ERR%"=="0" python fetch_cores.py dist\XrayHub\bin || set "ERR=1"
if "%ERR%"=="0" robocopy ..\router\build dist\XrayHub\bin\xrayhub-router xrayhub-router.exe >nul
if "%ERR%"=="0" if not exist dist\XrayHub\bin\xrayhub-router\xrayhub-router.exe set "ERR=1"
if "%ERR%"=="0" copy /y ..\LICENSE dist\XrayHub\LICENSE.txt >nul || set "ERR=1"
if exist "%KEEP%\" (
    if not exist "dist\XrayHub\" mkdir "dist\XrayHub"
    move "%KEEP%" "%CFG%" >nul || set "ERR=1"
)
popd
if not "%ERR%"=="0" pause
exit /b %ERR%

:fail
pause
:quit
popd
exit /b 1
