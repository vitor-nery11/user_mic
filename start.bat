@echo off
setlocal
set ROOT_DIR=%~dp0

if not exist "%ROOT_DIR%frontend\dist" (
  echo Compilando frontend React...
  pushd "%ROOT_DIR%frontend"
  call npm install && call npm run build
  popd
)

pushd "%ROOT_DIR%backend"
if not exist ".venv" (
  echo Criando ambiente virtual Python...
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)

start /b powershell -NoProfile -ExecutionPolicy Bypass -Command "$port = 8443; for ($i = 0; $i -lt 40; $i++) { try { $c = New-Object System.Net.Sockets.TcpClient; $ar = $c.BeginConnect('127.0.0.1', $port, $null, $null); if ($ar.AsyncWaitHandle.WaitOne(250)) { $c.EndConnect($ar); $c.Close(); Start-Process ('https://127.0.0.1:' + $port + '/pc'); break }; $c.Close() } catch {}; Start-Sleep -Milliseconds 250 }"
set PYTHONPATH=src
.venv\Scripts\python -u -m celular_mic.main %*
popd
