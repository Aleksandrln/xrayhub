@echo off
rem Установщики: сборка exe (run_build.bat), затем WiX -> dist\XrayHub-<версия>-<культура>.msi для каждой config\*.wxl.
rem run_build_msi.bat [культура] — только одна (ru-RU, en-US). Версия - config\version.txt.
rem Нужны .NET SDK 8+, WiX и его расширение UI (docs/windows.md, «Окружение WiX»):
rem   dotnet tool install --global wix --version 7.0.1
rem   wix extension add -g WixToolset.UI.wixext/7.0.1
rem   wix eula accept wix7
setlocal
chcp 65001 >nul
pushd "%~dp0"
set "HERE=%~dp0"
set "CULTURES=%~1"
if not defined CULTURES for %%f in (config\*.wxl) do call set "CULTURES=%%CULTURES%% %%~nf"
for %%c in (%CULTURES%) do if not exist "config\%%c.wxl" (
    echo Нет config\%%c.wxl
    goto fail
)
where wix >nul 2>nul || (
    echo Нет wix: dotnet tool install --global wix --version 7.0.1
    goto fail
)
for /f "usebackq delims=" %%v in ("config\version.txt") do set "VER=%%v"
call run_build.bat || goto quit
for %%c in (%CULTURES%) do call :pack %%c || goto fail
echo.
echo Готово:
for %%c in (%CULTURES%) do echo   %HERE%dist\XrayHub-%VER%-%%c.msi
popd
exit /b 0

:pack
set "MSI=dist\XrayHub-%VER%-%1.msi"
echo.
echo Упаковка %MSI% (WiX)...
python license_rtf.py %1 dist\License-%1.rtf || exit /b 1
wix build -arch x64 -ext WixToolset.UI.wixext -culture %1 -loc "config\%1.wxl" ^
    -d "Version=%VER%" -d "Culture=%1" -d "App=%HERE%dist\XrayHub" -d "Root=%HERE%.." -d "License=%HERE%dist\License-%1.rtf" ^
    -o "%MSI%" config\xrayhub.wxs || exit /b 1
exit /b 0

:fail
pause
:quit
popd
exit /b 1
