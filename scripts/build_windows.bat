@echo off
rem Builds build_out\dist\Wockcraft\Wockcraft.exe (engine). Needs: pip install pyinstaller
cd /d "%~dp0.."
set ROOT=%CD%
python -m PyInstaller "%ROOT%\engine\main.py" --name Wockcraft --noconsole --onedir --noconfirm --clean ^
  --icon "%ROOT%\assets\icon.ico" ^
  --distpath "%ROOT%\build_out\dist" --workpath "%ROOT%\build_out\work" --specpath "%ROOT%\build_out" ^
  --paths "%ROOT%\engine" --paths "%ROOT%" ^
  --add-data "%ROOT%\ui;ui" ^
  --add-data "%ROOT%\engine\xbox_cloud\windows;engine/xbox_cloud/windows" --add-data "%ROOT%\NOTICE;." --add-data "%ROOT%\LICENSE;." --add-data "%ROOT%\CREDITS.md;." --add-data "%ROOT%\README.md;." --add-data "%ROOT%\WORLD-CATALOG.md;." --add-data "%ROOT%\ADDON-CATALOG.md;." --add-data "%ROOT%\SEEDS.md;." ^
  --hidden-import app --hidden-import minecraft --hidden-import updater --hidden-import bootstrap --hidden-import ed25519 ^
  --hidden-import engine.app --hidden-import engine.minecraft --hidden-import engine.updater ^
  --hidden-import xbox_cloud.discovery --hidden-import xbox_cloud.native_bridge --hidden-import xbox_cloud.storage --hidden-import xbox_cloud.transport ^
  --hidden-import engine.xbox_cloud.discovery --hidden-import engine.xbox_cloud.native_bridge
rem 1.0.20: fail the build if runtime data did not land in _internal.
rem 1.0.19 shipped without SEEDS.md and the maps menu came up empty.
if errorlevel 1 exit /b %errorlevel%
for %%F in (SEEDS.md "ui\index.html" "ui\art\wockcraft-banner.jpg" "engine\xbox_cloud\windows\native_storage_broker.ps1") do (
  if not exist "%ROOT%\build_out\dist\Wockcraft\_internal\%%~F" (
    echo BUILD FAILED: bundled data missing: _internal\%%~F
    exit /b 1
  )
)
rem 1.0.23: exactly the 59 seed map pictures (custom builds use themed cards), no more, no less.
set /a MAPS=0
for %%F in ("%ROOT%\build_out\dist\Wockcraft\_internal\ui\art\maps\*.jpg") do set /a MAPS+=1
if not "%MAPS%"=="59" (
  echo BUILD FAILED: %MAPS% map pictures bundled, expected 59 seed maps
  exit /b 1
)
echo Bundled data checked: SEEDS.md, ui, map art, Xbox broker.
