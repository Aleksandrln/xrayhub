@echo off
rem Удаление XrayHub (ставится MSI в каталог программы; ярлык в «Пуске» и «Удалить» в «Параметры → Приложения»):
rem msiexec /x по коду продукта, затем по выбору — xray_config\ и core\; log\ — всегда. Каталог, код продукта и
rem язык — HKCU\Software\XrayHub (пишет MSI).
rem Работает копией из %TEMP%: msiexec удаляет и сам этот файл.
setlocal
chcp 65001 >nul
if not "%~1"=="--temp" (
    copy /y "%~f0" "%TEMP%\xrayhub-uninstall.bat" >nul || exit /b 1
    "%TEMP%\xrayhub-uninstall.bat" --temp
)
set "KEY=HKCU\Software\XrayHub"
set "CODE=" & set "DIR=" & set "CULTURE="
for /f "tokens=2,*" %%a in ('reg query "%KEY%" /v ProductCode 2^>nul ^| find "REG_SZ"') do set "CODE=%%b"
for /f "tokens=2,*" %%a in ('reg query "%KEY%" /v InstallDir 2^>nul ^| find "REG_SZ"') do set "DIR=%%b"
for /f "tokens=2,*" %%a in ('reg query "%KEY%" /v Culture 2^>nul ^| find "REG_SZ"') do set "CULTURE=%%b"
if defined DIR if "%DIR:~-1%"=="\" set "DIR=%DIR:~0,-1%"

if /i "%CULTURE%"=="ru-RU" (
    set "M_NONE=XrayHub не установлен."
    set "M_DATA=Удалить и настройки, подписки, ядра (xray_config, core) в %DIR%"
    set "M_CLOSE=XrayHub будет закрыт."
    set "M_DONE=XrayHub удалён."
) else (
    set "M_NONE=XrayHub is not installed."
    set "M_DATA=Also delete settings, subscriptions, cores (xray_config, core) in %DIR%"
    set "M_CLOSE=XrayHub will be closed."
    set "M_DONE=XrayHub has been uninstalled."
)
if not defined CODE (
    echo %M_NONE%
    goto end
)
set "DATA="
choice /c YN /m "%M_DATA%"
if errorlevel 1 if not errorlevel 2 set "DATA=1"
echo %M_CLOSE%
taskkill /f /im XrayHub.exe >nul 2>nul
rem Посредник с правами администратора и sb-router выходят сами, позже окна: до 10 с, пока их файлы заняты.
set "FREE="
for /l %%i in (1,1,10) do if not defined FREE (
    tasklist /nh 2>nul | findstr /i /b "XrayHub.exe sb-router.exe" >nul && ping -n 2 127.0.0.1 >nul || set "FREE=1"
)
start "" /wait msiexec /x %CODE%
set "RC=%errorlevel%"
rem 3010 — удалено, нужна перезагрузка; иное ненулевое — отмена или ошибка.
if not "%RC%"=="0" if not "%RC%"=="3010" goto end
if defined DIR rd /s /q "%DIR%\log" 2>nul
if defined DATA if defined DIR (
    rd /s /q "%DIR%\xray_config" 2>nul
    rd /s /q "%DIR%\core" 2>nul
)
rem Каталог — только если пуст: его мог выбрать пользователь вместе с чужими файлами.
if defined DIR rd "%DIR%" 2>nul
echo %M_DONE%

:end
pause
(goto) 2>nul & del "%~f0"
