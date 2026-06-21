@echo off
echo ================================================================
echo  Multi-Asset Bot -- .EXE Build
echo ================================================================

:: Abhängigkeiten sicherstellen
pip install pyinstaller pywebview --quiet

:: Build
pyinstaller ^
  --name "MultiAssetBot" ^
  --windowed ^
  --onedir ^
  --icon NONE ^
  --add-data "frontend;frontend" ^
  --add-data ".env;." ^
  --hidden-import "MetaTrader5" ^
  --hidden-import "webview" ^
  --hidden-import "webview.platforms.winforms" ^
  --hidden-import "clr" ^
  --collect-all "webview" ^
  app.py

echo.
echo ================================================================
echo  Fertig! Programm liegt in: dist\MultiAssetBot\MultiAssetBot.exe
echo  Die .env Datei liegt bereits drin -- Zugangsdaten eintragen.
echo ================================================================
pause
