import { useEffect, useRef, useState } from "react";

type ConnectionState = "idle" | "connecting" | "connected" | "muted" | "error";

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

  async function requestWakeLock() {
    if (!("wakeLock" in navigator) || wakeLockRef.current) return;
    try {
      const sentinel = await navigator.wakeLock.request("screen");
      wakeLockRef.current = sentinel;
      setWakeLockActive(true);
      sentinel.addEventListener("release", () => {
        if (wakeLockRef.current === sentinel) {
          wakeLockRef.current = null;
          setWakeLockActive(false);
        }
      });
    } catch {
      setWakeLockActive(false);
    }
  }

  function releaseWakeLock() {
    const sentinel = wakeLockRef.current;
    wakeLockRef.current = null;
    setWakeLockActive(false);
    if (sentinel) {
      sentinel.release().catch(() => {});
    }
  }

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

  useEffect(() => {
    return () => {
      releaseWakeLock();
    };
  }, []);

  function cleanup(nextState: ConnectionState, nextMessage: string) {
    releaseWakeLock();
    const ws = wsRef.current;
    wsRef.current = null;
    if (ws) {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "disconnect" }));
      }
      ws.close();
    }

    pcRef.current?.close();
    pcRef.current = null;

    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;

    if (remoteAudioRef.current) {
      remoteAudioRef.current.srcObject = null;
    }

    setState(nextState);
    setMessage(nextMessage);
  }

  async function connect() {
    const token = new URLSearchParams(window.location.search).get("token");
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
      const ws = new WebSocket(`wss://${window.location.host}/ws?token=${encodeURIComponent(token)}`);
      wsRef.current = ws;

      const pc = new RTCPeerConnection({ iceServers: [] });
      pcRef.current = pc;

      pc.ontrack = (event) => {
        if (!receiveAudio || !remoteAudioRef.current) return;
        const [remoteStream] = event.streams;
        remoteAudioRef.current.srcObject = remoteStream ?? new MediaStream([event.track]);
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
          ws.send(JSON.stringify({ type: "ice", candidate: event.candidate.toJSON() }));
        }
      };

      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
          cleanup("error", "Conexão WebRTC encerrada");
        }
      };

      ws.onopen = async () => {
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        ws.send(
          JSON.stringify({
            type: "offer",
            sdp: pc.localDescription?.sdp,
            sdpType: pc.localDescription?.type,
          })
        );
      };

      ws.onmessage = async (event) => {
        const data = JSON.parse(event.data);
        if (data.type === "answer") {
          await pc.setRemoteDescription({ type: data.sdpType, sdp: data.sdp });
          void requestWakeLock();
          setState("connected");
          setMessage(
            sendMic && receiveAudio
              ? "Microfone + Som do PC ativos"
              : sendMic
              ? "Transmitindo microfone para o PC"
              : "Reproduzindo som do PC"
          );
        } else if (data.type === "status") {
          if (data.status === "muted") {
            setState("muted");
            setMessage("Microfone mutado");
          } else if (data.status === "connected") {
            setState("connected");
            setMessage("Conectado ao PC");
          }
        } else if (data.type === "error") {
          setState("error");
          setMessage(data.message || "Erro na sessão");
        }
      };

      ws.onclose = () => {
        if (wsRef.current !== null) {
          cleanup("idle", "Desconectado");
        }
      };

      ws.onerror = () => cleanup("error", "Erro de conexão WebSocket");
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
    setSpeakerMuted(next);
    if (remoteAudioRef.current) {
      remoteAudioRef.current.muted = next;
    }
  }

  const badgeClass =
    state === "connected"
      ? "badge ok"
      : state === "muted"
      ? "badge muted"
      : state === "error"
      ? "badge err"
      : "badge";

  const isActive = state === "connected" || state === "muted";

  return (
    <main className="card">
      <h1>🎙️ Celular Mic</h1>
      <p className="subtitle">Áudio bidirecional seguro via Wi-Fi (WebRTC + TLS)</p>

      <div className={badgeClass}>{message}</div>
      {wakeLockActive && (
        <p className="subtitle" style={{ marginTop: "-10px", marginBottom: "14px" }}>
          🔒 Tela mantida ativa durante a conexão
        </p>
      )}

      <audio ref={remoteAudioRef} autoPlay playsInline />

      <div className="toggle-list">
        <label className="toggle-item">
          <input
            type="checkbox"
            checked={sendMic}
            disabled={isActive || state === "connecting"}
            onChange={(e) => setSendMic(e.target.checked)}
          />
          <span>Enviar microfone para o PC</span>
        </label>
        <label className="toggle-item">
          <input
            type="checkbox"
            checked={receiveAudio}
            disabled={isActive || state === "connecting"}
            onChange={(e) => setReceiveAudio(e.target.checked)}
          />
          <span>Ouvir som do PC no celular</span>
        </label>
      </div>

      {sendMic && receiveAudio && (
        <p className="subtitle" style={{ marginTop: "-6px", marginBottom: "14px", color: "#fbbf24" }}>
          ⚠️ Com microfone + som do PC ativos, o celular entra em modo chamada e reduz o volume. Para volume máximo, use fone ou desmarque o microfone.
        </p>
      )}

      <div className="actions">
        <button
          className="btn-primary"
          onClick={connect}
          disabled={state === "connecting" || isActive}
        >
          Conectar
        </button>
        <button className="btn-warn" onClick={toggleMicMute} disabled={!isActive || !sendMic}>
          {state === "muted" ? "Desmutar Mic" : "Mutar Mic"}
        </button>
        <button className="btn-secondary" onClick={toggleSpeakerMute} disabled={!isActive || !receiveAudio}>
          {speakerMuted ? "Ativar Som do PC" : "Silenciar Som do PC"}
        </button>
        <button
          className="btn-danger"
          onClick={() => cleanup("idle", "Desconectado")}
          disabled={!isActive && state !== "connecting"}
        >
          Desconectar
        </button>
      </div>
    </main>
  );
}
