@echo off
rem xrayhub-router.exe -> build\ (Go 1.25+). with_gvisor: stack mixed.
setlocal
pushd "%~dp0"
set CGO_ENABLED=0
go build -trimpath -tags with_gvisor -ldflags "-s -w" -o build\xrayhub-router.exe .
set "ERR=%errorlevel%"
popd
if not "%ERR%"=="0" pause
exit /b %ERR%
