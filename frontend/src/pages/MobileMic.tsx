import { useEffect, useRef, useState } from "react";

type ConnectionState = "idle" | "connecting" | "connected" | "muted" | "error";

function MicIcon({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
      <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
      <line x1="12" x2="12" y1="19" y2="22" />
    </svg>
  );
}

function WaveIcon({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 10v3" />
      <path d="M6 6v11" />
      <path d="M10 3v18" />
      <path d="M14 8v7" />
      <path d="M18 5v13" />
      <path d="M22 10v3" />
    </svg>
  );
}

function SpeakerIcon({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
      <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
    </svg>
  );
}

function PowerIcon({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M18.36 6.64a9 9 0 1 1-12.73 0" />
      <line x1="12" x2="12" y1="2" y2="12" />
    </svg>
  );
}

export function MobileMic() {
  const [state, setState] = useState<ConnectionState>("idle");
  const [message, setMessage] = useState("Pronto para conectar");
  const [sendMic, setSendMic] = useState(true);
  const [receiveAudio, setReceiveAudio] = useState(true);
  const [speakerMuted, setSpeakerMuted] = useState(false);
  const [wakeLockActive, setWakeLockActive] = useState(false);

  const wsRef = useRef<WebSocket | null>(null);
  const pcRef = useRef<RTCPeerConnection | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const remoteAudioRef = useRef<HTMLAudioElement | null>(null);
  const wakeLockRef = useRef<WakeLockSentinel | null>(null);
  const tokenRef = useRef<string | null>(null);
  const speakerMutedRef = useRef(false);
  const mountedRef = useRef(true);

  function extractToken(): string | null {
    if (tokenRef.current) {
      return tokenRef.current;
    }
    let found: string | null = null;
    const rawHash = window.location.hash.startsWith("#")
      ? window.location.hash.slice(1)
      : window.location.hash;
    if (rawHash) {
      found = new URLSearchParams(rawHash).get("token");
    }
    if (!found && window.location.search) {
      found = new URLSearchParams(window.location.search).get("token");
    }
    if (found) {
      tokenRef.current = found;
      // Remove o token da barra de endereço / histórico após guardar em memória.
      if (window.location.hash || window.location.search) {
        window.history.replaceState({}, document.title, window.location.pathname);
      }
    }
    return found;
  }

  async function requestWakeLock() {
    if (!("wakeLock" in navigator) || wakeLockRef.current) return;
    try {
      const sentinel = await navigator.wakeLock.request("screen");
      wakeLockRef.current = sentinel;
      if (mountedRef.current) setWakeLockActive(true);
      sentinel.addEventListener("release", () => {
        if (wakeLockRef.current === sentinel) {
          wakeLockRef.current = null;
          if (mountedRef.current) setWakeLockActive(false);
        }
      });
    } catch {
      if (mountedRef.current) setWakeLockActive(false);
    }
  }

  function releaseWakeLock(updateState = true) {
    const sentinel = wakeLockRef.current;
    wakeLockRef.current = null;
    if (updateState && mountedRef.current) {
      setWakeLockActive(false);
    }
    if (sentinel) {
      sentinel.release().catch(() => {});
    }
  }

  function teardownMedia(sendDisconnect: boolean) {
    const ws = wsRef.current;
    wsRef.current = null;
    if (ws) {
      if (sendDisconnect && ws.readyState === WebSocket.OPEN) {
        try {
          ws.send(JSON.stringify({ type: "disconnect" }));
        } catch {
          // ignora erro ao enviar disconnect no fechamento
        }
      }
      ws.close();
    }

    pcRef.current?.close();
    pcRef.current = null;

    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;

    if (remoteAudioRef.current) {
      remoteAudioRef.current.srcObject = null;
      remoteAudioRef.current.muted = false;
    }
    speakerMutedRef.current = false;
  }

  useEffect(() => {
    mountedRef.current = true;
    extractToken();
    return () => {
      mountedRef.current = false;
      releaseWakeLock(false);
      teardownMedia(true);
    };
  }, []);

  useEffect(() => {
    function handleVisibilityChange() {
      if (
        document.visibilityState === "visible" &&
        (state === "connected" || state === "muted")
      ) {
        void requestWakeLock();
      }
    }
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [state]);

  function cleanup(nextState: ConnectionState, nextMessage: string, sendDisconnect = true) {
    releaseWakeLock(true);
    teardownMedia(sendDisconnect);

    if (mountedRef.current) {
      setSpeakerMuted(false);
      setState(nextState);
      setMessage(nextMessage);
    }
  }

  async function connect() {
    const token = extractToken();
    if (!token) {
      setState("error");
      setMessage("Token ausente na URL");
      return;
    }

    if (!sendMic && !receiveAudio) {
      setState("error");
      setMessage("Selecione ao menos microfone ou áudio do PC");
      return;
    }

    setState("connecting");
    setMessage(sendMic ? "Solicitando microfone..." : "Conectando áudio do PC...");
    void requestWakeLock();

    try {
      let stream: MediaStream | null = null;
      if (sendMic) {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
          video: false,
        });
        streamRef.current = stream;
      }

      setMessage("Conectando ao PC via WebRTC...");
      const ws = new WebSocket(`wss://${window.location.host}/ws`);
      wsRef.current = ws;

      const pc = new RTCPeerConnection({ iceServers: [] });
      pcRef.current = pc;

      pc.ontrack = (event) => {
        if (!receiveAudio || !remoteAudioRef.current) return;
        const [remoteStream] = event.streams;
        remoteAudioRef.current.srcObject = remoteStream ?? new MediaStream([event.track]);
        remoteAudioRef.current.muted = speakerMutedRef.current;
        remoteAudioRef.current.play().catch(() => {});
      };

      if (stream) {
        for (const track of stream.getAudioTracks()) {
          pc.addTrack(track, stream);
        }
      } else if (receiveAudio) {
        pc.addTransceiver("audio", { direction: "recvonly" });
      }

      pc.onicecandidate = (event) => {
        if (event.candidate && ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: "ice", candidate: event.candidate.toJSON() }));
          } catch {
            // ignora erro transitório ao enviar candidato ICE
          }
        }
      };

      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
          cleanup("error", "Conexão WebRTC encerrada");
        }
      };

      ws.onopen = async () => {
        try {
          ws.send(JSON.stringify({ type: "auth", token }));
          const offer = await pc.createOffer();
          await pc.setLocalDescription(offer);
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(
              JSON.stringify({
                type: "offer",
                sdp: pc.localDescription?.sdp,
                sdpType: pc.localDescription?.type,
              })
            );
          }
        } catch (err) {
          const errMsg = err instanceof Error ? err.message : String(err);
          cleanup("error", `Erro na negociação WebRTC: ${errMsg}`, false);
        }
      };

      ws.onmessage = async (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.type === "answer") {
            await pc.setRemoteDescription({ type: data.sdpType, sdp: data.sdp });
            void requestWakeLock();
            if (mountedRef.current) {
              setState("connected");
              setMessage(
                sendMic && receiveAudio
                  ? "Microfone + Som do PC ativos"
                  : sendMic
                  ? "Transmitindo microfone para o PC"
                  : "Reproduzindo som do PC"
              );
            }
          } else if (data.type === "status") {
            const isMuted = data.status === "muted";
            const currentStream = streamRef.current;
            if (currentStream) {
              for (const track of currentStream.getAudioTracks()) {
                track.enabled = !isMuted;
              }
            }
            if (mountedRef.current) {
              if (isMuted) {
                setState("muted");
                setMessage("Microfone mutado");
              } else if (data.status === "connected") {
                setState("connected");
                setMessage("Conectado ao PC");
              }
            }
          } else if (data.type === "error") {
            if (mountedRef.current) {
              setState("error");
              setMessage(data.message || "Erro na sessão");
            }
          }
        } catch (err) {
          const errMsg = err instanceof Error ? err.message : String(err);
          cleanup("error", `Erro ao processar mensagem do servidor: ${errMsg}`, false);
        }
      };

      ws.onclose = (event: CloseEvent) => {
        if (wsRef.current !== null) {
          const reason = event?.reason ? event.reason : "Desconectado";
          cleanup(event?.code === 1008 ? "error" : "idle", reason, false);
        }
      };

      ws.onerror = () => cleanup("error", "Erro de conexão WebSocket", false);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : String(err);
      cleanup("error", `Erro ao conectar: ${errMsg}`);
    }
  }

  function toggleMicMute() {
    const stream = streamRef.current;
    const ws = wsRef.current;
    if (!stream || !ws || ws.readyState !== WebSocket.OPEN) return;

    const nextMuted = state !== "muted";
    for (const track of stream.getAudioTracks()) {
      track.enabled = !nextMuted;
    }
    ws.send(JSON.stringify({ type: "mute", muted: nextMuted }));
  }

  function toggleSpeakerMute() {
    const next = !speakerMuted;
    speakerMutedRef.current = next;
    setSpeakerMuted(next);
    if (remoteAudioRef.current) {
      remoteAudioRef.current.muted = next;
    }
  }

  const isActive = state === "connected" || state === "muted";
  const isBusy = isActive || state === "connecting";

  const pillClass =
    state === "connected"
      ? "status-pill ok"
      : state === "muted"
      ? "status-pill muted"
      : state === "error"
      ? "status-pill err"
      : state === "connecting"
      ? "status-pill connecting"
      : "status-pill";

  const pillText =
    state === "connected"
      ? "Conectado"
      : state === "muted"
      ? "Mutado"
      : state === "error"
      ? "Erro"
      : state === "connecting"
      ? "Conectando"
      : "Pronto";

  const heroRingClass =
    state === "connected"
      ? "hero-ring active"
      : state === "muted"
      ? "hero-ring muted"
      : state === "error"
      ? "hero-ring error"
      : "hero-ring";

  const heroTitle =
    state === "connected"
      ? "Transmissão ativa"
      : state === "muted"
      ? "Microfone mutado"
      : state === "connecting"
      ? "Conectando..."
      : state === "error"
      ? "Falha na conexão"
      : "Pronto para conectar";

  return (
    <main className="mobile-shell">
      <header className="mobile-header">
        <div className="mobile-brand">
          <div className="brand-mark sm">
            <MicIcon size={17} />
          </div>
          <h1>Celular Mic</h1>
        </div>
        <span className={pillClass}>
          <span className="status-dot" />
          {pillText}
        </span>
      </header>

      <section className="mobile-hero">
        <div className={heroRingClass}>
          <div className="hero-core">
            {state === "connected" ? <WaveIcon size={30} /> : <MicIcon size={28} />}
          </div>
        </div>
        <div>
          <h2 className="mobile-hero-title">{heroTitle}</h2>
          <p className="mobile-hero-sub">{message}</p>
        </div>
        {wakeLockActive && (
          <div className="wakelock-pill">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <rect width="18" height="11" x="3" y="11" rx="2" ry="2" />
              <path d="M7 11V7a5 5 0 0 1 10 0v4" />
            </svg>
            <span>Tela mantida ativa</span>
          </div>
        )}
      </section>

      <audio ref={remoteAudioRef} autoPlay playsInline />

      {!isActive && (
        <section className="mode-card" aria-label="Modos de áudio">
          <span className="section-kicker">Modos de áudio</span>

          <label className={`mode-row${isBusy ? " disabled" : ""}`}>
            <input
              className="mode-checkbox"
              type="checkbox"
              checked={sendMic}
              disabled={isBusy}
              onChange={(e) => setSendMic(e.target.checked)}
            />
            <div className="mode-info">
              <div className="icon-box accent">
                <MicIcon size={17} />
              </div>
              <div>
                <span className="mode-title">Enviar microfone para o PC</span>
                <span className="mode-sub">Celular → PC (Celular_Mic)</span>
              </div>
            </div>
            <span className={`switch-track${sendMic ? " on" : ""}`} aria-hidden="true">
              <span className="switch-thumb" />
            </span>
          </label>

          <div className="mode-divider" />

          <label className={`mode-row${isBusy ? " disabled" : ""}`}>
            <input
              className="mode-checkbox"
              type="checkbox"
              checked={receiveAudio}
              disabled={isBusy}
              onChange={(e) => setReceiveAudio(e.target.checked)}
            />
            <div className="mode-info">
              <div className="icon-box">
                <SpeakerIcon size={17} />
              </div>
              <div>
                <span className="mode-title">Ouvir som do PC no celular</span>
                <span className="mode-sub">PC → Celular (Celular_Speaker)</span>
              </div>
            </div>
            <span className={`switch-track${receiveAudio ? " on" : ""}`} aria-hidden="true">
              <span className="switch-thumb" />
            </span>
          </label>
        </section>
      )}

      <section className="quick-grid" aria-label="Controles rápidos">
        <button
          type="button"
          className={`quick-tile${state === "muted" ? " is-muted" : ""}`}
          onClick={toggleMicMute}
          disabled={!isActive || !sendMic}
        >
          <div className="icon-box accent">
            <MicIcon size={19} />
          </div>
          <span>{state === "muted" ? "Desmutar Mic" : "Mutar Mic"}</span>
          <span
            className={`quick-tile-state${
              !isActive || !sendMic ? "" : state === "muted" ? " warn" : " ok"
            }`}
          >
            {!sendMic ? "Desativado" : state === "muted" ? "Mutado" : isActive ? "Ativo" : "Aguardando"}
          </span>
        </button>

        <button
          type="button"
          className={`quick-tile${speakerMuted && isActive ? " is-muted" : ""}`}
          onClick={toggleSpeakerMute}
          disabled={!isActive || !receiveAudio}
        >
          <div className="icon-box">
            <SpeakerIcon size={19} />
          </div>
          <span>{speakerMuted ? "Ativar Som do PC" : "Silenciar Som do PC"}</span>
          <span
            className={`quick-tile-state${
              !isActive || !receiveAudio ? "" : speakerMuted ? " warn" : " ok"
            }`}
          >
            {!receiveAudio ? "Desativado" : speakerMuted ? "Silenciado" : isActive ? "Ativo" : "Aguardando"}
          </span>
        </button>
      </section>

      {sendMic && receiveAudio && (
        <div className="warning-banner" role="note">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
            <path d="M12 9v4" />
            <path d="M12 17h.01" />
          </svg>
          <span>
            {isActive
              ? "Os botões acima mutam cada canal sem desconectar. Para sair do modo chamada e ter volume máximo, desconecte e desmarque o microfone."
              : "Com os dois modos ativos, o celular entra em modo chamada e reduz o volume. Use fone para melhor resultado."}
          </span>
        </div>
      )}

      <div className="mobile-actions">
        {!isActive ? (
          <button
            type="button"
            className="btn btn-primary btn-cta"
            onClick={connect}
            disabled={state === "connecting"}
          >
            {state === "connecting" ? "Conectando..." : "Conectar"}
          </button>
        ) : (
          <button
            type="button"
            className="btn btn-danger btn-cta"
            onClick={() => cleanup("idle", "Desconectado")}
          >
            <PowerIcon size={18} />
            <span>Desconectar</span>
          </button>
        )}
        <span className="mobile-footer-note">
          WebRTC · TLS · {window.location.host || "rede local"}
        </span>
      </div>
    </main>
  );
}
