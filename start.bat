@echo off
chcp 65001 >nul
rem ============================================================
rem  現品・工程実績管理アプリ 起動
rem    start.bat          … 起動（dist が無ければ自動でビルド）
rem    start.bat build    … ビルドし直してから起動
rem  終了は stop.bat
rem ============================================================
setlocal
cd /d "%~dp0"
set "PORT=8000"
set "URL=http://127.0.0.1:%PORT%/"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"

rem --- すでに起動中ならブラウザを開くだけ ---
curl -s -o nul "%URL%"
if not errorlevel 1 (
    echo すでに起動しています。ブラウザを開きます: %URL%
    start "" "%URL%"
    goto :end
)

rem --- ビルド（dist が無い、または引数 build） ---
if /i "%~1"=="build" goto :build
if not exist "dist\index.html" goto :build
goto :serve

:build
if not exist "%VENV_PY%" call :setup
if not exist "%VENV_PY%" goto :fail
echo ビルドしています（数分かかります）...
set "PYTHONUTF8=1"
set "PATH=%~dp0.venv\Scripts;%PATH%"
"%VENV_PY%" tools\build_web.py
if errorlevel 1 goto :fail

:serve
if exist "%VENV_PY%" (set "PY=%VENV_PY%") else (set "PY=py")
echo サーバーを起動しています...
start "genpin-server" /min "%PY%" -m http.server -d dist %PORT% --bind 127.0.0.1

rem --- 応答を待つ（最大30秒） ---
set /a WAIT=0
:wait
ping -n 2 127.0.0.1 >nul
curl -s -o nul "%URL%"
if not errorlevel 1 goto :open
set /a WAIT+=1
if %WAIT% lss 30 goto :wait
echo サーバーが応答しません。最小化された「genpin-server」ウィンドウを確認してください。
goto :fail

:open
echo 起動しました: %URL%
echo （初回は「初期データを準備しています」のあと十数秒でホームが出ます）
echo 終了するときは stop.bat を実行してください。
start "" "%URL%"
goto :end

rem --- 初回だけ：Python 3.13 の仮想環境と依存物を用意 ---
:setup
echo 初回セットアップ：仮想環境(.venv)を作成します...
py -3.13 -m venv .venv 2>nul
if not exist "%VENV_PY%" py -V:Astral/CPython3.13.18 -m venv .venv 2>nul
if not exist "%VENV_PY%" (
    echo Python 3.13 が見つかりません。インストールしてから再実行してください。
    exit /b 1
)
"%VENV_PY%" -m pip install "flet[all]==1.1.4"
if errorlevel 1 exit /b 1
call npm ci
exit /b 0

:fail
echo.
echo 起動に失敗しました。
pause
exit /b 1

:end
timeout /t 3 >nul
endlocal
