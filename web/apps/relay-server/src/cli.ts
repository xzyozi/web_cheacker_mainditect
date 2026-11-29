import { createWcmRelayServer } from "./server.js";

declare const process: {
  readonly env: Record<string, string | undefined>;
  on(event: "SIGINT" | "SIGTERM", listener: () => void): void;
  exit(code?: number): never;
};

function parsePort(raw: string | undefined, fallback: number): number {
  if (raw === undefined || raw.trim() === "") {
    return fallback;
  }
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isInteger(parsed) || parsed < 0 || parsed > 65535) {
    throw new Error(`Invalid WCM_RELAY_PORT: ${raw}`);
  }
  return parsed;
}

async function main(): Promise<void> {
  const apiBaseUrl = (process.env.WCM_API_BASE_URL ?? "http://127.0.0.1:8080").trim();
  const storeAuthToken = process.env.WCM_AUTH_TOKEN?.trim() || undefined;
  const host = (process.env.WCM_RELAY_HOST ?? "127.0.0.1").trim();
  const port = parsePort(process.env.WCM_RELAY_PORT, 8787);

  const server = await createWcmRelayServer({
    apiBaseUrl,
    storeAuthToken,
    host,
    port,
    autoCreateRooms: true,
  });
  console.log(`[wcm-relay-server] listening on ${server.baseUrl} (api=${apiBaseUrl})`);

  let closing = false;
  const shutdown = () => {
    if (closing) {
      return;
    }
    closing = true;
    void server.close().then(
      () => process.exit(0),
      (err) => {
        console.error("[wcm-relay-server] shutdown error:", err);
        process.exit(1);
      },
    );
  };

  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}

void main().catch((err) => {
  console.error("[wcm-relay-server] failed to start:", err);
  process.exit(1);
});
