@echo off
chcp 65001 >nul
rem ============================================================
rem  現品・工程実績管理アプリ 終了
rem  ポート 8000 で待ち受けている Python のサーバーを止める
rem ============================================================
setlocal
set "PORT=8000"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ids = Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique;" ^
  "$procs = $ids | ForEach-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue } | Where-Object { $_.ProcessName -like 'python*' -or $_.ProcessName -eq 'py' };" ^
  "if (-not $procs) { exit 1 }; $procs | Stop-Process -Force; exit 0"

if errorlevel 1 (
    echo アプリは起動していません（ポート %PORT% に Python のサーバーがありません）。
) else (
    echo アプリを終了しました。
)
timeout /t 3 >nul
endlocal
