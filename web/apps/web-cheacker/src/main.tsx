import "@ops-ui/kit/styles.css";
import { OpsApiClient } from "@ops-ui/kit";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { WebCheackerConsole, resolveApiBaseUrl } from "./App.js";

const client = new OpsApiClient({
  baseUrl: resolveApiBaseUrl(import.meta.env.VITE_API_BASE_URL as string | undefined),
});

const relayUrl = (import.meta.env.VITE_RELAY_URL as string | undefined)?.trim() || undefined;

createRoot(document.getElementById("root") as HTMLElement).render(
  <StrictMode>
    <WebCheackerConsole client={client} relayUrl={relayUrl} />
  </StrictMode>,
);
