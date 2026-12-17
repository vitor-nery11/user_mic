import { useEffect, useState } from "react";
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
  mobileUrl: string;
  tlsFingerprint: string;
  client: ClientSnapshot | null;
}

interface LogsResponse {
  logFile: string;
  lines: string[];
}

export function PcDashboard() {
  const [snapshot, setSnapshot] = useState<PcSnapshot | null>(null);
  const [qrDataUrl, setQrDataUrl] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [copied, setCopied] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const [logFile, setLogFile] = useState<string>("");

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

    fetch("/api/pc/status")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data: PcSnapshot) => {
        if (active) setSnapshot(data);
      })
      .catch((err) => {
        if (active) setError(`Erro ao carregar painel: ${err.message}`);
      });

    fetchLogs();

    const wsUrl = `wss://${window.location.host}/api/pc/ws`;
    ws = new WebSocket(wsUrl);
    ws.onmessage = (event) => {
      if (!active) return;
      const data: PcSnapshot = JSON.parse(event.data);
      setSnapshot(data);
      fetchLogs();
    };
    ws.onerror = () => {
      if (active) setError("Conexão em tempo real com o servidor local falhou.");
    };

    return () => {
      active = false;
      ws?.close();
    };
  }, []);

  useEffect(() => {
    if (!snapshot?.mobileUrl) return;
    QRCode.toDataURL(snapshot.mobileUrl, { width: 220, margin: 1 }).then(setQrDataUrl);
  }, [snapshot?.mobileUrl]);

  async function postAction(endpoint: string, body?: object) {
    setError("");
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
  }

  async function copyUrl() {
    if (!snapshot?.mobileUrl) return;
    await navigator.clipboard.writeText(snapshot.mobileUrl);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  const badgeClass =
    snapshot?.status === "connected"
      ? "badge ok"
      : snapshot?.status === "muted"
      ? "badge muted"
      : "badge";

  const statusLabel =
    snapshot?.status === "connected"
      ? "Celular conectado e transmitindo"
      : snapshot?.status === "muted"
      ? "Microfone mutado pelo controle"
      : "Aguardando celular conectar";

  return (
    <main className="card pc">
      <h1>🎙️ Celular Mic — Painel do PC</h1>
      <p className="subtitle">
        Áudio geral do PC (YouTube, gravações, navegador) • Entrada: <strong>Celular_Mic</strong> • Saída: <strong>Celular_Speaker</strong>
      </p>

      <div className={error ? "badge err" : badgeClass}>
        {error || statusLabel}
      </div>

      {snapshot && (
        <div className="pc-grid">
          <div className="qr-box">
            {qrDataUrl ? <img src={qrDataUrl} alt="QR Code para conectar celular" /> : "Gerando QR..."}
          </div>

          <div>
            <div className="info-block">
              <div className="info-label">Dispositivo conectado</div>
              <div className="info-value">
                {snapshot.client
                  ? `${snapshot.client.remoteIp} (${snapshot.client.userAgent})`
                  : "Nenhum dispositivo conectado"}
              </div>
            </div>

            <div className="info-block">
              <div className="info-label">Link seguro do celular</div>
              <div className="info-value">{snapshot.mobileUrl}</div>
            </div>

            <div className="info-block">
              <div className="info-label">Fingerprint TLS (SHA-256)</div>
              <div className="info-value">{snapshot.tlsFingerprint}</div>
            </div>

            <div className="actions row">
              <button className="btn-secondary" onClick={copyUrl}>
                {copied ? "Link copiado!" : "Copiar link"}
              </button>
              <button
                className="btn-warn"
                onClick={() => postAction("/api/pc/mute", { muted: !snapshot.muted })}
                disabled={!snapshot.client}
              >
                {snapshot.muted ? "Desmutar Mic" : "Mutar Mic"}
              </button>
              <button
                className="btn-secondary"
                onClick={() => postAction("/api/pc/speaker-mute", { muted: !snapshot.speakerMuted })}
                disabled={!snapshot.client}
              >
                {snapshot.speakerMuted ? "Ativar Som PC" : "Mutar Som PC"}
              </button>
              <button
                className="btn-danger"
                onClick={() => postAction("/api/pc/disconnect")}
                disabled={!snapshot.client}
              >
                Desconectar
              </button>
              <button
                className="btn-primary"
                onClick={() => postAction("/api/pc/rotate-token")}
              >
                Novo Token (Revogar)
              </button>
            </div>
          </div>
        </div>
      )}

      <section className="logs-section">
        <div className="logs-header">
          <div>
            <h2>Logs do Sistema</h2>
            {logFile && <div className="info-value">{logFile}</div>}
          </div>
          <button className="btn-secondary" onClick={fetchLogs}>
            Atualizar Logs
          </button>
        </div>
        <pre className="log-box">
          {logs.length > 0 ? logs.join("\n") : "Nenhum log registrado ainda."}
        </pre>
      </section>
    </main>
  );
}
