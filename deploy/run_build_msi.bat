@echo off
rem Установщик: сборка exe (run_build.bat), затем WiX -> dist\XrayHub-<версия>-<культура>.msi.
rem run_build_msi.bat [ru-RU|en-US] — язык мастера, по умолчанию ru-RU. Версия - config\version.txt.
rem Нужны .NET SDK 8+, WiX и его расширение UI (docs/windows.md, «Окружение WiX»):
rem   dotnet tool install --global wix --version 7.0.1
rem   wix extension add -g WixToolset.UI.wixext/7.0.1
rem   wix eula accept wix7
setlocal
chcp 65001 >nul
pushd "%~dp0"
set "CULTURE=%~1"
if not defined CULTURE set "CULTURE=ru-RU"
if not exist "config\%CULTURE%.wxl" (
    echo Нет config\%CULTURE%.wxl: ru-RU или en-US
    goto fail
)
where wix >nul 2>nul || (
    echo Нет wix: dotnet tool install --global wix --version 7.0.1
    goto fail
)
for /f "usebackq delims=" %%v in ("config\version.txt") do set "VER=%%v"
call run_build.bat || goto quit
set "MSI=dist\XrayHub-%VER%-%CULTURE%.msi"
python license_rtf.py %CULTURE% dist\License-%CULTURE%.rtf || goto fail
wix build -arch x64 -ext WixToolset.UI.wixext -culture %CULTURE% -loc "config\%CULTURE%.wxl" ^
    -d "Version=%VER%" -d "Culture=%CULTURE%" -d "App=%~dp0dist\XrayHub" -d "Root=%~dp0.." -d "License=%~dp0dist\License-%CULTURE%.rtf" ^
    -o "%MSI%" config\xrayhub.wxs || goto fail
echo %~dp0%MSI%
popd
exit /b 0

:fail
pause
:quit
popd
exit /b 1
