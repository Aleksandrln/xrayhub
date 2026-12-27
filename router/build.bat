@echo off
rem sb-router.exe -> build\ (Go 1.25+). with_gvisor: stack mixed.
rem goversioninfo: exe description, version and icon (versioninfo.json) -> .syso, go build links it.
setlocal
pushd "%~dp0"
set CGO_ENABLED=0
echo Building sb-router.exe...
for /f "usebackq delims=" %%v in ("..\deploy\config\version.txt") do set "VER=%%v"
for /f %%v in ('go list -m -f "{{.Version}}" github.com/sagernet/sing-box') do set "SB=%%v"
go run github.com/josephspurrier/goversioninfo/cmd/goversioninfo@v1.7.0 -description "XrayHub router (based on sing-box %SB:~1%)" -file-version %VER% -product-version %VER% -propagate-ver-strings -o resource_windows_amd64.syso versioninfo.json || goto end
go build -trimpath -tags with_gvisor -ldflags "-s -w" -o build\sb-router.exe .
:end
set "ERR=%errorlevel%"
rem Commit of the sources; vcs.modified=true - with uncommitted changes.
if "%ERR%"=="0" go version -m build\sb-router.exe | findstr vcs.
popd
if not "%ERR%"=="0" pause
exit /b %ERR%
