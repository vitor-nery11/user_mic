# Celular Mic (Híbrido: Linux + Windows)

Sistema seguro de áudio bidirecional via Wi-Fi (HTTPS + WebRTC), usando **FastAPI** no backend e **React + TypeScript** no frontend.

- **Celular → PC (Microfone do sistema):** grave áudios no PC, use em sites no navegador, chamadas ou qualquer aplicativo.
- **PC → Celular (Som do sistema):** ouça vídeos do YouTube, filmes, músicas e qualquer áudio do PC direto no celular.

## Arquitetura

- `frontend/`: React + TypeScript + Vite + Vitest (`/pc` para o Painel do PC, `/` para o celular).
- `backend/src/celular_mic/`:
  - `controllers/`: rotas FastAPI HTTP/WebSocket (`web_controller.py`, `pc_api_controller.py`).
  - `services/`: regras de negócio e WebRTC (`mic_service.py`, `webrtc_peer.py`).
  - `repositories/`: estado da sessão (`session_repository.py`) e adaptador híbrido de áudio (`audio_repository.py`: PipeWire no Linux, VB-Cable/sounddevice no Windows).
  - `models/` & `core/`: schemas Pydantic, segurança (token CSPRNG, rate limit, Origin/loopback) e TLS local.

## Como executar

### Linux (Fedora / Ubuntu / Arch com PipeWire)
```bash
./start.sh
```
O servidor define automaticamente `Celular_Mic` (entrada) e `Celular_Speaker` (saída) como padrão do sistema enquanto estiver rodando, e restaura seus dispositivos originais ao encerrar.
*(No Fedora, se o celular não carregar a página, libere a porta: `sudo firewall-cmd --add-port=8443/tcp`)*

### Windows
1. Instale o driver gratuito **VB-Cable** (`https://vb-audio.com/Cable/`) e reinicie se solicitado.
2. Execute **`start.bat`** (dois cliques ou pelo terminal).
3. Nas configurações de Som do Windows, selecione **`CABLE Output (VB-Audio Virtual Cable)`** como microfone padrão para gravações/navegador.
4. Para ouvir o som do PC no celular no Windows, habilite **Mixagem Estéreo (Stereo Mix)** ou configure `CELULAR_SPEAKER_DEVICE`.

### Docker / Docker Compose (Linux)
```bash
docker compose up --build -d
```
Depois abra `https://127.0.0.1:8443/pc` no navegador do PC.
*(Para encerrar e remover os dispositivos virtuais: `docker compose down`.)*

## Testes

- **Backend (`pytest`):**
  ```bash
  cd backend && .venv/bin/pytest -v
  ```
- **Frontend (`vitest`):**
  ```bash
  cd frontend && npm test
  ```
