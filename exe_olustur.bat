@echo off
cd /d "%~dp0"
set PY=py
py --version >nul 2>&1 || set PY=python
%PY% --version >nul 2>&1 || goto yok
%PY% -m pip install pywebview pyinstaller || goto hata
%PY% -m PyInstaller --onefile --windowed --icon gitar.ico --name PlaylistOneri app.py || goto hata
echo Hazir: dist\PlaylistOneri.exe
pause
exit /b
:yok
echo Python bulunamadi. python.org adresinden kur ve "Add python.exe to PATH" kutusunu isaretle.
pause
exit /b
:hata
echo Kurulum basarisiz. Yukaridaki hatayi kontrol et.
pause
