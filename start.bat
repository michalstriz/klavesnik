@echo off
cd /d "%~dp0"
set KLAVESNIK_LAUNCHER=1

if not exist "venv\Scripts\python.exe" (
    echo Vytvarim virtualni prostredi...
    python -m venv venv
    if errorlevel 1 (
        echo Python nenalezen nebo se nepodarilo vytvorit venv.
        pause
        exit /b 1
    )
)

:run
echo Kontroluji balicky, pri prvnim spusteni to chvili potrva...
"venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check -q
if errorlevel 1 (
    echo Instalace balicku selhala.
    pause
    exit /b 1
)

"venv\Scripts\python.exe" gui.py
set RC=%errorlevel%
if "%RC%"=="42" goto update
if not "%RC%"=="0" pause
goto :eof

:update
echo Aplikuji aktualizaci...
"venv\Scripts\python.exe" apply_update.py
goto run
