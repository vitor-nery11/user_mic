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

start "" "https://127.0.0.1:8443/pc"
set PYTHONPATH=src
.venv\Scripts\python -u -m celular_mic.main %*
popd
