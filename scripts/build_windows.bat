@echo off
rem Builds build_out\dist\Wockcraft\Wockcraft.exe (engine). Needs: pip install pyinstaller
cd /d "%~dp0.."
set ROOT=%CD%
rem 1.0.42: native Mojang LevelDB for ~local_player. CI builds it first
rem (scripts\build_leveldb_mcpe.bat); a local build without it builds it
rem here rather than shipping an engine whose Player tab refuses.
if not exist "%ROOT%\build_out\leveldb\leveldb_mcpe.dll" (
  call "%ROOT%\scripts\build_leveldb_mcpe.bat" || exit /b 1
)
rem 1.0.56: Servers tab proxy (CI builds build_out\proxy\nethernet-proxy.exe
rem from pinned FlowLabsWorks/NetherNetProxy v0.2.1). A local build without
rem it still builds; the Servers tab then says the proxy is missing.
set PROXY_ARG=
if exist "%ROOT%\build_out\proxy\nethernet-proxy.exe" (
  set PROXY_ARG=--add-binary "%ROOT%\build_out\proxy\nethernet-proxy.exe;."
) else (
  echo WARNING: nethernet-proxy.exe missing -- Servers tab Join will refuse plainly.
)
python -m PyInstaller "%ROOT%\engine\main.py" --name Wockcraft --noconsole --onedir --noconfirm --clean ^
  --icon "%ROOT%\assets\icon.ico" ^
  --distpath "%ROOT%\build_out\dist" --workpath "%ROOT%\build_out\work" --specpath "%ROOT%\build_out" ^
  --paths "%ROOT%\engine" --paths "%ROOT%" ^
  --add-data "%ROOT%\ui;ui" ^
  --add-binary "%ROOT%\build_out\leveldb\leveldb_mcpe.dll;." %PROXY_ARG% ^
  --add-data "%ROOT%\licenses\LEVELDB-MCPE-LICENSE.txt;." --add-data "%ROOT%\licenses\ZLIB-LICENSE.txt;." ^
  --add-data "%ROOT%\engine\xbox_cloud\windows;engine/xbox_cloud/windows" --add-data "%ROOT%\NOTICE;." --add-data "%ROOT%\LICENSE;." --add-data "%ROOT%\CREDITS.md;." --add-data "%ROOT%\README.md;." --add-data "%ROOT%\WORLD-CATALOG.md;." --add-data "%ROOT%\ADDON-CATALOG.md;." --add-data "%ROOT%\SEEDS.md;." ^
  --hidden-import app --hidden-import minecraft --hidden-import servers1056 --hidden-import engine.servers1056 --hidden-import updater --hidden-import bootstrap --hidden-import ed25519 --hidden-import leveldb_player ^
  --hidden-import engine.app --hidden-import engine.minecraft --hidden-import engine.updater --hidden-import engine.leveldb_player ^
  --hidden-import xbox_cloud.discovery --hidden-import xbox_cloud.native_bridge --hidden-import xbox_cloud.storage --hidden-import xbox_cloud.transport ^
  --hidden-import engine.xbox_cloud.discovery --hidden-import engine.xbox_cloud.native_bridge
rem 1.0.55: *.b64 files are GitHub binary carriers only (workflow restores
rem the real .png/.jpg from them before building); nothing at runtime loads
rem them, so keep them out of the shipped bundle.
del /s /q "%ROOT%\build_out\dist\Wockcraft\_internal\*.b64" >nul 2>nul
rem Fail the build if runtime data did not land in _internal.
if errorlevel 1 exit /b %errorlevel%
for %%F in (leveldb_mcpe.dll LEVELDB-MCPE-LICENSE.txt ZLIB-LICENSE.txt SEEDS.md "ui\index.html" "ui\art\wockcraft-banner.jpg" "engine\xbox_cloud\windows\native_storage_broker.ps1") do (
  if not exist "%ROOT%\build_out\dist\Wockcraft\_internal\%%~F" (
    echo BUILD FAILED: bundled data missing: _internal\%%~F
    exit /b 1
  )
)
rem 1.0.29: 0 map pictures -- no computed renders, no seed cards.
set /a MAPS=0
for %%F in ("%ROOT%\build_out\dist\Wockcraft\_internal\ui\art\maps\*.jpg") do set /a MAPS+=1
if not "%MAPS%"=="0" (
  echo BUILD FAILED: %MAPS% map pictures bundled, expected 0
  exit /b 1
)
echo Bundled data checked: leveldb_mcpe.dll + licences, SEEDS.md, ui, 0 map pictures, Xbox broker.
