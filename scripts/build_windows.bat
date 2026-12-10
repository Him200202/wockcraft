@echo off
rem Builds build_out\dist\Wockcraft\Wockcraft.exe (engine). Needs: pip install pyinstaller
cd /d "%~dp0.."
set ROOT=%CD%
python -m PyInstaller "%ROOT%\engine\main.py" --name Wockcraft --noconsole --onedir --noconfirm --clean ^
  --icon "%ROOT%\assets\icon.ico" ^
  --distpath "%ROOT%\build_out\dist" --workpath "%ROOT%\build_out\work" --specpath "%ROOT%\build_out" ^
  --paths "%ROOT%\engine" --paths "%ROOT%" ^
  --add-data "%ROOT%\ui;ui" ^
  --add-data "%ROOT%\engine\xbox_cloud\windows;engine/xbox_cloud/windows" --add-data "%ROOT%\NOTICE;." --add-data "%ROOT%\LICENSE;." --add-data "%ROOT%\CREDITS.md;." --add-data "%ROOT%\README.md;." --add-data "%ROOT%\WORLD-CATALOG.md;." --add-data "%ROOT%\ADDON-CATALOG.md;." ^
  --hidden-import app --hidden-import minecraft --hidden-import updater --hidden-import bootstrap --hidden-import ed25519 ^
  --hidden-import engine.app --hidden-import engine.minecraft --hidden-import engine.updater ^
  --hidden-import xbox_cloud.discovery --hidden-import xbox_cloud.native_bridge --hidden-import xbox_cloud.storage --hidden-import xbox_cloud.transport ^
  --hidden-import engine.xbox_cloud.discovery --hidden-import engine.xbox_cloud.native_bridge
