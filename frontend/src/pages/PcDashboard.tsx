import { useEffect, useRef, useState } from "react";
import QRCode from "qrcode";

interface ClientSnapshot {
  remoteIp: string;
  userAgent: string;
  connectedAt: string;
}

interface PcSnapshot {
  status: "waiting" | "connected" | "muted";
  muted: boolean;
  speakerMuted?: boolean;
  noiseReduction?: boolean;
  micLevel?: number;
  speakerLevel?: number;
  inputDeviceName?: string;
  outputDeviceName?: string;
  mobileUrl: string;
  tlsFingerprint: string;
  client: ClientSnapshot | null;
}

interface LevelsMessage {
  type: "levels";
  micLevel: number;
  speakerLevel: number;
}

interface LogsResponse {
  logFile: string;
  lines: string[];
}

function MicIcon({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
      <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
      <line x1="12" x2="12" y1="19" y2="22" />
    </svg>
  );
}

function SpeakerIcon({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" />
      <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
      <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
    </svg>
  );
}

function LevelMeter({
  active,
  level,
  tone,
}: {
  active: boolean;
  level: number;
  tone: "accent" | "dark";
}) {
  const clamped = Math.max(0, Math.min(1, level));
  const filledCount = active ? Math.round(clamped * 8) : 0;
  return (
    <div
      className="meter"
      role="meter"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={active ? Math.round(clamped * 100) : 0}
    >
      {Array.from({ length: 8 }).map((_, idx) => (
        <span
          key={idx}
          className={`meter-seg${idx < filledCount ? ` ${tone}` : ""}`}
        />
      ))}
    </div>
  );
}

export function PcDashboard() {
  const [snapshot, setSnapshot] = useState<PcSnapshot | null>(null);
  const [qrDataUrl, setQrDataUrl] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [copied, setCopied] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const [logFile, setLogFile] = useState<string>("");
  const [micLevel, setMicLevel] = useState<number>(0);
  const [speakerLevel, setSpeakerLevel] = useState<number>(0);
  const copyTimerRef = useRef<number | null>(null);

  async function fetchLogs() {
    try {
      const res = await fetch("/api/pc/logs?lines=100");
      if (!res.ok) return;
      const data: LogsResponse = await res.json();
      setLogFile(data.logFile);
      setLogs(data.lines);
    } catch {
      // ignora erro transitório ao atualizar logs
    }
  }

  useEffect(() => {
    let active = true;
    let ws: WebSocket | null = null;
    let reconnectTimer: number | null = null;
    let attempt = 0;

    fetch("/api/pc/status")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data: PcSnapshot) => {
        if (active) {
          setSnapshot(data);
          setMicLevel(data.micLevel ?? 0);
          setSpeakerLevel(data.speakerLevel ?? 0);
        }
      })
      .catch((err) => {
        if (active) setError(`Erro ao carregar painel: ${err.message}`);
      });

    fetchLogs();

    function connectWs() {
      if (!active) return;
      const wsUrl = `wss://${window.location.host}/api/pc/ws`;
      ws = new WebSocket(wsUrl);
      ws.onopen = () => {
        attempt = 0;
        if (active) setError("");
      };
      ws.onmessage = (event) => {
        if (!active) return;
        try {
          const data: PcSnapshot | LevelsMessage = JSON.parse(event.data);
          if ("type" in data) {
            if (data.type === "levels") {
              setMicLevel(data.micLevel);
              setSpeakerLevel(data.speakerLevel);
            }
            return;
          }
          setSnapshot(data);
          setMicLevel(data.micLevel ?? 0);
          setSpeakerLevel(data.speakerLevel ?? 0);
          fetchLogs();
        } catch {
          if (active) setError("Resposta inválida recebida do servidor local.");
        }
      };
      ws.onerror = () => {
        if (active) setError("Conexão em tempo real com o servidor local falhou.");
      };
      ws.onclose = () => {
        if (!active) return;
        const delay = Math.min(10000, 1000 * Math.pow(2, attempt));
        attempt += 1;
        reconnectTimer = window.setTimeout(connectWs, delay);
      };
    }

    connectWs();

    return () => {
      active = false;
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      ws?.close();
    };
  }, []);

  useEffect(() => {
    if (!snapshot?.mobileUrl) return;
    QRCode.toDataURL(snapshot.mobileUrl, { width: 220, margin: 1 })
      .then(setQrDataUrl)
      .catch(() => {});
  }, [snapshot?.mobileUrl]);

  async function postAction(endpoint: string, body?: object) {
    setError("");
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!res.ok) {
        setError(`Falha na ação (${res.status})`);
        return;
      }
      const data: PcSnapshot = await res.json();
      setSnapshot(data);
      setMicLevel(data.micLevel ?? 0);
      setSpeakerLevel(data.speakerLevel ?? 0);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setError(`Erro ao comunicar com o servidor: ${msg}`);
    }
  }

  async function copyUrl() {
    if (!snapshot?.mobileUrl) return;
    try {
      await navigator.clipboard.writeText(snapshot.mobileUrl);
      setCopied(true);
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("Não foi possível copiar o link automaticamente.");
    }
  }

  const pillClass = error
    ? "status-pill err"
    : snapshot?.status === "connected"
    ? "status-pill ok"
    : snapshot?.status === "muted"
    ? "status-pill muted"
    : "status-pill";

  const statusLabel = error
    ? error
    : snapshot?.status === "connected"
    ? "Celular conectado e transmitindo"
    : snapshot?.status === "muted"
    ? "Microfone mutado pelo controle"
    : "Aguardando celular conectar";

  let displayHost = window.location.host;
  if (snapshot?.mobileUrl) {
    try {
      displayHost = new URL(snapshot.mobileUrl).host;
    } catch {
      displayHost = window.location.host;
    }
  }

  const isConnected = Boolean(snapshot?.client);
  const micActive = isConnected && !snapshot?.muted;
  const speakerActive = isConnected && !snapshot?.speakerMuted;
  const noiseEnabled = snapshot?.noiseReduction !== false;

  return (
    <main className="pc-shell">
      <header className="pc-header">
        <div className="pc-brand">
          <div className="brand-mark">
            <MicIcon size={19} />
          </div>
          <div>
            <h1 className="pc-title">Celular Mic</h1>
            <p className="pc-subtitle">Painel do PC · Áudio bidirecional</p>
          </div>
        </div>

        <div className="pc-header-meta">
          <div className="route-chip">
            <span className="route-chip-label">IN</span>
            <span className="route-chip-value">{snapshot?.inputDeviceName || "Celular_Mic"}</span>
          </div>
          <div className="route-chip">
            <span className="route-chip-label">OUT</span>
            <span className="route-chip-value">{snapshot?.outputDeviceName || "Celular_Speaker"}</span>
          </div>
          <div className={pillClass} role="status">
            <span className="status-dot" />
            <span>{statusLabel}</span>
          </div>
        </div>
      </header>

      <div className="pc-workspace">
        <section className="panel" aria-label="Pareamento e segurança">
          <div className="panel-header">
            <div>
              <span className="section-kicker">Pareamento</span>
              <h2 className="panel-title">Conectar celular</h2>
              <p className="panel-desc">
                Escaneie o código pela câmera do celular na mesma rede Wi-Fi.
              </p>
            </div>
            <span className="tls-tag">TLS · WSS</span>
          </div>

          <div className="qr-stage">
            <div className="qr-frame">
              {qrDataUrl ? (
                <img src={qrDataUrl} alt="QR Code para conectar celular" />
              ) : (
                "Gerando QR..."
              )}
            </div>
            <span className="qr-host">{displayHost}</span>
          </div>

          <div className="link-field-group">
            <span className="section-kicker">Link seguro</span>
            <div className="link-field">
              <span className="link-field-text" title={snapshot?.mobileUrl ?? ""}>
                {snapshot?.mobileUrl || "Carregando link..."}
              </span>
              <button
                type="button"
                className="btn btn-dark"
                onClick={copyUrl}
                disabled={!snapshot?.mobileUrl}
              >
                {copied ? "Copiado!" : "Copiar"}
              </button>
            </div>
          </div>

          <div className="meta-list">
            <div className="meta-row">
              <span className="meta-label">Dispositivo</span>
              <span className="meta-value">
                {snapshot?.client
                  ? `${snapshot.client.remoteIp} (${snapshot.client.userAgent})`
                  : "Nenhum dispositivo"}
              </span>
            </div>
            <div className="meta-row">
              <span className="meta-label">Fingerprint TLS</span>
              <span className="meta-value">{snapshot?.tlsFingerprint || "—"}</span>
            </div>
            <div className="meta-row">
              <span className="meta-label">Transporte</span>
              <span className={`meta-value${isConnected ? " ok" : ""}`}>
                {isConnected ? "WebRTC · DTLS-SRTP" : "Aguardando"}
              </span>
            </div>
          </div>

          <button
            type="button"
            className="btn btn-subtle"
            onClick={() => postAction("/api/pc/rotate-token")}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4" />
            </svg>
            <span>Novo token (Revogar atual)</span>
          </button>

          <div className="tls-note">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <rect width="18" height="11" x="3" y="11" rx="2" ry="2" />
              <path d="M7 11V7a5 5 0 0 1 10 0v4" />
            </svg>
            <span>Certificado local autoassinado. Aceite uma única vez no celular.</span>
          </div>
        </section>

        <div className="pc-right-col">
          <section className="panel" aria-label="Controles de áudio">
            <div className="panel-header">
              <div>
                <span className="section-kicker">Controles de áudio</span>
                <h2 className="panel-title">Canais em tempo real</h2>
              </div>
              <span className={`status-pill${isConnected ? " ok" : ""}`}>
                <span className="status-dot" />
                {isConnected ? "Bidirecional ativo" : "Em espera"}
              </span>
            </div>

            <div className="channel-grid">
              <div className="channel-card">
                <div className="channel-top">
                  <div className="channel-identity">
                    <div className="icon-box accent">
                      <MicIcon size={17} />
                    </div>
                    <div>
                      <div className="channel-name">Microfone</div>
                      <div className="channel-dir">Celular → PC</div>
                    </div>
                  </div>
                  <span
                    className={`mini-pill${
                      !isConnected ? "" : snapshot?.muted ? " warn" : " ok"
                    }`}
                  >
                    {!isConnected ? "IDLE" : snapshot?.muted ? "MUTADO" : "ATIVO"}
                  </span>
                </div>

                <LevelMeter active={micActive} level={micLevel} tone="accent" />

                <button
                  type="button"
                  className={snapshot?.muted ? "btn btn-warn" : "btn btn-surface"}
                  onClick={() => postAction("/api/pc/mute", { muted: !snapshot?.muted })}
                  disabled={!isConnected}
                >
                  {snapshot?.muted ? "Desmutar Mic" : "Mutar Mic"}
                </button>
              </div>

              <div className="channel-card">
                <div className="channel-top">
                  <div className="channel-identity">
                    <div className="icon-box">
                      <SpeakerIcon size={17} />
                    </div>
                    <div>
                      <div className="channel-name">Som do PC</div>
                      <div className="channel-dir">PC → Celular</div>
                    </div>
                  </div>
                  <span
                    className={`mini-pill${
                      !isConnected ? "" : snapshot?.speakerMuted ? " warn" : " ok"
                    }`}
                  >
                    {!isConnected ? "IDLE" : snapshot?.speakerMuted ? "MUDO" : "ATIVO"}
                  </span>
                </div>

                <LevelMeter active={speakerActive} level={speakerLevel} tone="dark" />

                <button
                  type="button"
                  className={snapshot?.speakerMuted ? "btn btn-warn" : "btn btn-surface"}
                  onClick={() =>
                    postAction("/api/pc/speaker-mute", { muted: !snapshot?.speakerMuted })
                  }
                  disabled={!isConnected}
                >
                  {snapshot?.speakerMuted ? "Ativar Som PC" : "Mutar Som PC"}
                </button>
              </div>
            </div>

            <div className="secondary-row">
              <button
                type="button"
                className="dsp-toggle"
                onClick={() =>
                  postAction("/api/pc/noise-reduction", {
                    enabled: !noiseEnabled,
                  })
                }
                aria-pressed={noiseEnabled}
              >
                <span className={`switch-track${noiseEnabled ? " on" : ""}`} aria-hidden="true">
                  <span className="switch-thumb" />
                </span>
                <span>
                  <span className="dsp-title">
                    Redução de ruído (DSP): {noiseEnabled ? "ON" : "OFF"}
                  </span>
                  <span className="dsp-sub">
                    {noiseEnabled
                      ? "Supressão ativa na entrada do microfone"
                      : "Entrada sem filtro de ruído"}
                  </span>
                </span>
              </button>

              <button
                type="button"
                className="btn btn-danger"
                onClick={() => postAction("/api/pc/disconnect")}
                disabled={!isConnected}
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M18.36 6.64a9 9 0 1 1-12.73 0" />
                  <line x1="12" x2="12" y1="2" y2="12" />
                </svg>
                <span>Desconectar</span>
              </button>
            </div>
          </section>

          <section className="panel" aria-label="Logs do sistema">
            <div className="panel-header">
              <div>
                <span className="section-kicker">Logs do Sistema</span>
                {logFile && <div className="log-file-path">{logFile}</div>}
              </div>
              <button type="button" className="btn btn-subtle" onClick={fetchLogs}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
                  <path d="M3 3v5h5" />
                  <path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16" />
                  <path d="M16 16h5v5" />
                </svg>
                <span>Atualizar</span>
              </button>
            </div>

            <pre className="log-console">
              {logs.length > 0 ? logs.join("\n") : "Nenhum log registrado ainda."}
            </pre>
          </section>
        </div>
      </div>
    </main>
  );
}
