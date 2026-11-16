@echo off
rem Установщик: сборка exe (run_build.bat), затем WiX -> dist\XrayHub-<версия>.msi. Версия - config\version.txt.
rem Нужны .NET SDK 8+ и WiX (README, «Установщик MSI»):
rem   dotnet tool install --global wix --version 7.0.1
rem   wix eula accept wix7
setlocal
chcp 65001 >nul
pushd "%~dp0"
where wix >nul 2>nul || (
    echo Нет wix: dotnet tool install --global wix --version 7.0.1
    goto fail
)
for /f "usebackq delims=" %%v in ("config\version.txt") do set "VER=%%v"
call run_build.bat || goto quit
set "MSI=dist\XrayHub-%VER%.msi"
wix build -arch x64 -d "Version=%VER%" -d "App=%~dp0dist\XrayHub" -d "Root=%~dp0.." -o "%MSI%" config\xrayhub.wxs || goto fail
echo %~dp0%MSI%
popd
exit /b 0

:fail
pause
:quit
popd
exit /b 1
