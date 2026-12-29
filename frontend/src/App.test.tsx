import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

vi.mock("qrcode", () => ({
  default: {
    toDataURL: vi.fn().mockResolvedValue("data:image/png;base64,FAKEQR"),
  },
}));

class MockWebSocket {
  static OPEN = 1;
  readyState = MockWebSocket.OPEN;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  close = vi.fn();
  send = vi.fn();
}

describe("Celular Mic Frontend (React + TypeScript)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal("WebSocket", MockWebSocket);
  });

  it("renderiza a interface do celular em / com fragmento #token= e limpa a barra de endereço", () => {
    window.history.pushState({}, "", "/#token=abc123");
    render(<App />);
    expect(screen.getByRole("heading", { name: /Celular Mic/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Conectar$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Mutar Mic/i })).toBeDisabled();
    expect(screen.getByText(/Ouvir som do PC no celular/i)).toBeInTheDocument();
    expect(window.location.hash).toBe("");
    expect(window.location.search).toBe("");
  });

  it("mostra erro no celular quando token estiver ausente na URL", async () => {
    window.history.pushState({}, "", "/");
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /^Conectar$/i }));
    expect(await screen.findByText(/Token ausente na URL/i)).toBeInTheDocument();
  });

  it("renderiza o painel do PC em /pc e carrega status, dispositivos reais, QR Code e logs", async () => {
    window.history.pushState({}, "", "/pc");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string) => {
        if (String(url).includes("/api/pc/logs")) {
          return {
            ok: true,
            json: async () => ({
              logFile: "/home/virtus/.local/share/celular-mic/logs/celular-mic.log",
              lines: ["2026-12-13 [INFO] Servidor iniciado"],
            }),
          };
        }
        return {
          ok: true,
          json: async () => ({
            status: "waiting",
            muted: false,
            inputDeviceName: "CABLE Input (VB-Audio)",
            outputDeviceName: "LED MONITOR [Loopback]",
            mobileUrl: "https://192.168.10.16:8443/#token=test-tok",
            tlsFingerprint: "AA:BB:CC",
            client: null,
          }),
        };
      })
    );

    render(<App />);
    expect(screen.getByText(/Painel do PC/i)).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText(/Aguardando celular conectar/i)).toBeInTheDocument();
      expect(screen.getByText(/CABLE Input \(VB-Audio\)/i)).toBeInTheDocument();
      expect(screen.getByText(/LED MONITOR \[Loopback\]/i)).toBeInTheDocument();
      expect(screen.getByText(/AA:BB:CC/i)).toBeInTheDocument();
      expect(screen.getByText(/Servidor iniciado/i)).toBeInTheDocument();
      expect(screen.getByAltText(/QR Code para conectar celular/i)).toHaveAttribute(
        "src",
        "data:image/png;base64,FAKEQR"
      );
    });
  });
});
