@echo off
rem Packages the Wockcraft desktop app: renames the PyInstaller engine exe and
rem publishes the C# WebView2 shell (desktop\WockcraftShell) as Wockcraft.exe.
rem Run after scripts\build_windows.bat, on Windows with the .NET 8 SDK.
rem
rem Result in build_out\dist\Wockcraft\:
rem   Wockcraft.exe        <- the shell: what the user double-clicks (real app window)
rem   WockcraftEngine.exe  <- the engine, renamed (byte-identical, only the name changes)
rem   _internal\          <- the engine's bundled Python + libraries
rem   build.json          <- {flavour: windows-app, version, wockcraft: true} for self-update
cd /d "%~dp0.."
set ROOT=%CD%
set DIST=%ROOT%\build_out\dist\Wockcraft
if not exist "%DIST%\Wockcraft.exe" (
  echo engine build missing: run scripts\build_windows.bat first
  exit /b 1
)
where dotnet >nul 2>nul
if errorlevel 1 (
  echo .NET 8 SDK not found: install it from https://dotnet.microsoft.com/download
  exit /b 1
)
move /y "%DIST%\Wockcraft.exe" "%DIST%\WockcraftEngine.exe" >nul
dotnet publish "%ROOT%\desktop\WockcraftShell\WockcraftShell.csproj" -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:DebugType=none -o "%DIST%"
if errorlevel 1 (
  echo shell publish failed: restoring the engine name
  move /y "%DIST%\WockcraftEngine.exe" "%DIST%\Wockcraft.exe" >nul
  exit /b 1
)
rem 1.0.55: WebView2 *.xml are API docs only; the runtime never loads them.
del /q "%DIST%\Microsoft.Web.WebView2.*.xml" >nul 2>nul
if not exist "%DIST%\Wockcraft.exe" (
  echo shell publish produced no Wockcraft.exe
  exit /b 1
)
rem build.json: the marker engine/updater.py reads to self-update this app
rem (flavour windows-app, wockcraft true). Version comes from engine\app.py.
powershell -NoProfile -Command "$v=(Select-String -Path '%ROOT%\engine\app.py' -Pattern \"^VERSION = '([^']+)'\").Matches[0].Groups[1].Value; Set-Content -NoNewline -Path '%DIST%\build.json' -Value ('{\"flavour\": \"windows-app\", \"version\": \"' + $v + '\", \"wockcraft\": true}')"
if errorlevel 1 (
  echo build.json could not be written
  exit /b 1
)
rem 1.0.58: the Servers proxy + licences must still be in _internal
rem after the shell publish (1.0.56/1.0.57 shipped without them).
for %%F in (nethernet-proxy.exe NETHERNETPROXY-LICENSE.txt NETHERNETPROXY-THIRD-PARTY.md) do (
  if not exist "%DIST%\_internal\%%~F" (
    echo PACKAGE FAILED: _internal\%%~F missing after shell publish -- refusing to package without the Servers proxy.
    exit /b 1
  )
)
"%DIST%\_internal\nethernet-proxy.exe" -version
if errorlevel 1 (
  echo PACKAGE FAILED: _internal\nethernet-proxy.exe -version failed
  exit /b 1
)
dir "%DIST%\Wockcraft.exe" "%DIST%\WockcraftEngine.exe" "%DIST%\build.json" "%DIST%\_internal\nethernet-proxy.exe"
