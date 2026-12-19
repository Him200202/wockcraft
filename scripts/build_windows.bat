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
rem 1.0.56 Servers tab proxy, fixed 1.0.58: build it HERE, always.
rem 1.0.56/1.0.57 shipped without it because the proxy steps added to
rem the workflow file never reached GitHub (tree-swap shipping does not
rem update .github/workflows), CI ran the old workflow, and this script
rem only warned and skipped --add-binary. Now scripts\build_proxy.ps1
rem builds the pinned FlowLabsWorks/NetherNetProxy v0.2.1 (downloading
rem the tag source if the workflow did not check it out) and any failure
rem fails the whole build. No proxy, no Wockcraft zip.
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\build_proxy.ps1"
if errorlevel 1 (
  echo BUILD FAILED: could not build nethernet-proxy.exe -- refusing to ship without the Servers proxy.
  exit /b 1
)
if not exist "%ROOT%\build_out\proxy\nethernet-proxy.exe" (
  echo BUILD FAILED: nethernet-proxy.exe missing after build_proxy.ps1
  exit /b 1
)
python -m PyInstaller "%ROOT%\engine\main.py" --name Wockcraft --noconsole --onedir --noconfirm --clean ^
  --icon "%ROOT%\assets\icon.ico" ^
  --distpath "%ROOT%\build_out\dist" --workpath "%ROOT%\build_out\work" --specpath "%ROOT%\build_out" ^
  --paths "%ROOT%\engine" --paths "%ROOT%" ^
  --add-data "%ROOT%\ui;ui" ^
  --add-binary "%ROOT%\build_out\leveldb\leveldb_mcpe.dll;." --add-binary "%ROOT%\build_out\proxy\nethernet-proxy.exe;." ^
  --add-data "%ROOT%\licenses\LEVELDB-MCPE-LICENSE.txt;." --add-data "%ROOT%\licenses\ZLIB-LICENSE.txt;." --add-data "%ROOT%\licenses\NETHERNETPROXY-LICENSE.txt;." --add-data "%ROOT%\licenses\NETHERNETPROXY-THIRD-PARTY.md;." ^
  --add-data "%ROOT%\engine\xbox_cloud\windows;engine/xbox_cloud/windows" --add-data "%ROOT%\NOTICE;." --add-data "%ROOT%\LICENSE;." --add-data "%ROOT%\CREDITS.md;." --add-data "%ROOT%\README.md;." --add-data "%ROOT%\WORLD-CATALOG.md;." --add-data "%ROOT%\ADDON-CATALOG.md;." --add-data "%ROOT%\SEEDS.md;." ^
  --hidden-import app --hidden-import minecraft --hidden-import servers1056 --hidden-import engine.servers1056 --hidden-import updater --hidden-import bootstrap --hidden-import ed25519 --hidden-import leveldb_player ^
  --hidden-import engine.app --hidden-import engine.minecraft --hidden-import engine.updater --hidden-import engine.leveldb_player ^
  --hidden-import xbox_cloud.discovery --hidden-import xbox_cloud.native_bridge --hidden-import xbox_cloud.storage --hidden-import xbox_cloud.transport ^
  --hidden-import engine.xbox_cloud.discovery --hidden-import engine.xbox_cloud.native_bridge
if errorlevel 1 exit /b %errorlevel%
rem 1.0.55: *.b64 files are GitHub binary carriers only (workflow restores
rem the real .png/.jpg from them before building); nothing at runtime loads
rem them, so keep them out of the shipped bundle.
del /s /q "%ROOT%\build_out\dist\Wockcraft\_internal\*.b64" >nul 2>nul
rem Fail the build if runtime data did not land in _internal.
for %%F in (nethernet-proxy.exe NETHERNETPROXY-LICENSE.txt NETHERNETPROXY-THIRD-PARTY.md leveldb_mcpe.dll LEVELDB-MCPE-LICENSE.txt ZLIB-LICENSE.txt SEEDS.md "ui\index.html" "ui\art\wockcraft-banner.jpg" "engine\xbox_cloud\windows\native_storage_broker.ps1") do (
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
"%ROOT%\build_out\dist\Wockcraft\_internal\nethernet-proxy.exe" -version
if errorlevel 1 (
  echo BUILD FAILED: bundled _internal\nethernet-proxy.exe -version failed
  exit /b 1
)
echo Bundled data checked: nethernet-proxy.exe + licences, leveldb_mcpe.dll + licences, SEEDS.md, ui, 0 map pictures, Xbox broker.
