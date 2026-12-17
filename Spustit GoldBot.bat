@echo off
setlocal EnableExtensions
title GoldBot
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

echo.
echo   ================================================
echo    GoldBot - algoritmicke obchodovanie zlata
echo    Iba DEMO / paper trading - ziadne skutocne peniaze
echo   ================================================
echo.

set "VPY=.venv\Scripts\python.exe"
if exist "%VPY%" goto deps

rem ---------- 1) Python ----------
set "PY="
call :find_python
if defined PY goto make_venv

echo [1/3] Python 3.10+ nebol najdeny - instalujem Python 3.12 cez winget...
where winget >nul 2>&1
if errorlevel 1 goto no_python
winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
call :find_python
if defined PY goto make_venv

:no_python
echo.
echo   Python sa nepodarilo nainstalovat automaticky.
echo   1. Otvori sa stranka python.org - stiahnite a nainstalujte Python 3.12
echo   2. Pri instalacii zaskrtnite "Add python.exe to PATH"
echo   3. Potom spustite tento subor znova
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:make_venv
echo [1/3] Pripravujem prostredie pre bota (.venv)...
%PY% -m venv .venv
if errorlevel 1 goto venv_fail
goto deps

:venv_fail
echo   Nepodarilo sa vytvorit prostredie .venv.
pause
exit /b 1

rem ---------- 2) kniznice (iba pri prvom spusteni alebo po aktualizacii) ----------
:deps
fc /b requirements.txt .venv\installed-requirements.txt >nul 2>&1
if not errorlevel 1 goto run
echo [2/3] Instalujem kniznice - prve spustenie trva 1 az 3 minuty...
"%VPY%" -m pip install --disable-pip-version-check -q --upgrade pip
"%VPY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto pip_fail
echo   Instalujem MetaTrader5 - volitelne, pre RoboForex MT5...
"%VPY%" -m pip install --disable-pip-version-check -q MetaTrader5 >nul 2>&1
if errorlevel 1 echo   MetaTrader5 sa nenainstaloval - R StocksTrader funguje aj bez neho.
copy /y requirements.txt .venv\installed-requirements.txt >nul
goto run

:pip_fail
echo.
echo   Instalacia kniznic zlyhala - skontrolujte pripojenie na internet a skuste znova.
pause
exit /b 1

rem ---------- 3) spustenie ----------
:run
echo [3/3] Spustam GoldBot - o chvilu sa otvori prehliadac na http://127.0.0.1:8000
echo       Bota ukoncite zatvorenim tohto okna.
echo.
"%VPY%" -m goldbot
echo.
echo GoldBot sa ukoncil.
pause
exit /b 0

rem ---------- hladanie Pythonu 3.10+ ----------
:find_python
for %%C in ("py -3.12" "py -3.13" "py -3.11" "py -3.10" "py -3" "python") do (
  if not defined PY (
    %%~C -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PY=%%~C"
  )
)
if defined PY exit /b 0
for %%V in (312 313 311 310) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
)
exit /b 0
