import "@testing-library/jest-dom/vitest";
import { OpsApiClient, createMemoryTokenStore } from "@ops-ui/kit";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { WebCheackerConsole, resolveApiBaseUrl, resolveRelayUrl, urlHostLabel } from "../src/App.js";

function jsonRes(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function createAuthenticatedClient(fetchImpl: typeof fetch): OpsApiClient {
  const tokenStore = createMemoryTokenStore();
  tokenStore.setToken("test-token");
  return new OpsApiClient({ tokenStore, fetchImpl });
}

describe("WebCheackerConsole", () => {
  it("プロファイルURL一覧・URL追加・設定編集・スキャン実行がAPIと連動する", async () => {
    let urls = [
      {
        id: 1,
        profile: "jav",
        url: "https://example.com/news",
        run_code: "",
        result_vl: "hash1",
        updated_datetime: "2026-11-29T00:00:00Z",
        full_scan_datetime: "2026-11-29T00:00:00Z",
        css_selector_list: ["main"],
        web_page_type: "plane",
        image_filename: "",
        created_at: "2026-11-29T00:00:00Z",
      },
    ];
    let config = { scan: { worker_threads: 2, timeout_per_url: 60 }, notification: { type: "none" }, screenshot: { enabled: true } };

    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.endsWith("/api/health")) return jsonRes({ status: "ok", auth_configured: true });
      if (url.endsWith("/api/auth/me")) return jsonRes({ subject: "operator" });
      if (url.endsWith("/api/profiles")) return jsonRes({ profiles: ["jav"] });
      if (url.endsWith("/api/profiles/jav/urls") && method === "GET") return jsonRes({ profile: "jav", urls });
      if (url.endsWith("/api/profiles/jav/urls") && method === "POST") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as { url: string };
        const created = { ...urls[0]!, id: 2, url: parsed.url };
        urls = [...urls, created];
        return jsonRes({ profile: "jav", item: created }, 201);
      }
      if (url.includes("/api/profiles/jav/urls?url=") && method === "DELETE") {
        const target = decodeURIComponent(url.split("?url=")[1] ?? "");
        urls = urls.filter((row) => row.url !== target);
        return jsonRes({ deleted: true });
      }
      if (url.endsWith("/api/profiles/jav/config") && method === "GET") {
        return jsonRes({ profile: "jav", source: "common", config });
      }
      if (url.endsWith("/api/profiles/jav/config") && method === "PUT") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as { config: typeof config };
        config = parsed.config;
        return jsonRes({ profile: "jav", source: "profile", config });
      }
      if (url.endsWith("/api/profiles/jav/scans") && method === "GET") return jsonRes({ profile: "jav", jobs: [] });
      if (url.endsWith("/api/profiles/jav/scans") && method === "POST") {
        return jsonRes(
          {
            job: {
              id: "job-12345678",
              status: "running",
              trigger_source: "web",
              started_at: "2026-11-29T00:00:00Z",
              finished_at: "",
              exit_code: null,
              error_message: "",
              summary: {},
            },
          },
          202,
        );
      }
      return jsonRes({ error: "not_found" }, 404);
    });

    const client = createAuthenticatedClient(fetchMock);
    render(<WebCheackerConsole client={client} />);

    expect(await screen.findByText("https://example.com/news")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("追加する監視URL"), { target: { value: "https://example.com/added" } });
    fireEvent.click(screen.getByRole("button", { name: "URL を追加" }));
    expect(await screen.findByText("https://example.com/added")).toBeInTheDocument();

    // カードをクリックすると詳細ドロワーにURL情報・コピー・削除操作が出る
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(window.navigator, "clipboard", {
      value: { writeText: writeTextMock },
      configurable: true,
    });
    fireEvent.click(screen.getByRole("button", { name: "https://example.com/added の詳細を開く" }));
    const detail = await screen.findByRole("dialog", { name: "example.com" });
    expect(within(detail).getByText("plane")).toBeInTheDocument();
    expect(within(detail).getByText("main")).toBeInTheDocument();
    fireEvent.click(within(detail).getByRole("button", { name: "URL をコピー" }));
    await waitFor(() => {
      expect(writeTextMock).toHaveBeenCalledWith("https://example.com/added");
      expect(within(detail).getByRole("button", { name: "コピー済み" })).toBeInTheDocument();
    });
    fireEvent.click(within(detail).getByRole("button", { name: "この URL を削除" }));
    await waitFor(() => {
      expect(screen.queryByText("https://example.com/added")).not.toBeInTheDocument();
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByText("https://example.com/news")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "設定 (config.yaml)" })[0]!);
    expect(await screen.findByLabelText("同時スキャン数 (worker_threads)")).toHaveValue(2);
    fireEvent.change(screen.getByLabelText("同時スキャン数 (worker_threads)"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "設定を保存" }));
    await waitFor(() => {
      expect(screen.getByText("設定を保存しました")).toBeInTheDocument();
    });

    fireEvent.click(screen.getAllByRole("button", { name: "スキャン実行・履歴" })[0]!);
    fireEvent.click(await screen.findByRole("button", { name: "スキャンを実行" }));
    await waitFor(() => {
      expect(screen.getByText(/ジョブを開始しました/)).toBeInTheDocument();
    });
  });

  it("APIエラー時にURL追加エラーを表示する", async () => {
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.endsWith("/api/health")) return jsonRes({ status: "ok", auth_configured: true });
      if (url.endsWith("/api/auth/me")) return jsonRes({ subject: "operator" });
      if (url.endsWith("/api/profiles")) return jsonRes({ profiles: ["jav"] });
      if (url.endsWith("/api/profiles/jav/urls") && method === "GET") return jsonRes({ profile: "jav", urls: [] });
      if (url.endsWith("/api/profiles/jav/urls") && method === "POST") {
        return jsonRes({ error: "duplicate_url", message: "URL already registered" }, 409);
      }
      if (url.endsWith("/api/profiles/jav/config")) return jsonRes({ profile: "jav", source: "default", config: {} });
      if (url.endsWith("/api/profiles/jav/scans")) return jsonRes({ profile: "jav", jobs: [] });
      return jsonRes({ error: "not_found" }, 404);
    });

    const client = createAuthenticatedClient(fetchMock);
    render(<WebCheackerConsole client={client} />);

    fireEvent.change(await screen.findByLabelText("追加する監視URL"), {
      target: { value: "https://example.com/dup" },
    });
    fireEvent.click(screen.getByRole("button", { name: "URL を追加" }));

    expect(await screen.findByText(/URL already registered/)).toBeInTheDocument();
  });

  it("/api/health の relay_enabled=true を自動検出して /relay を使用する（明示 relayUrl が優先）", async () => {
    const sameOriginClient = new OpsApiClient({ tokenStore: createMemoryTokenStore() });
    const remoteClient = new OpsApiClient({
      baseUrl: "http://127.0.0.1:8080/",
      tokenStore: createMemoryTokenStore(),
    });
    expect(resolveRelayUrl(undefined, false, sameOriginClient)).toBeUndefined();
    expect(resolveRelayUrl(undefined, true, sameOriginClient)).toBe("/relay");
    expect(resolveRelayUrl(undefined, true, remoteClient)).toBe("http://127.0.0.1:8080/relay");
    expect(resolveRelayUrl("https://custom.relay.local", true, sameOriginClient)).toBe("https://custom.relay.local");
    expect(resolveRelayUrl("https://custom.relay.local", false, sameOriginClient)).toBe("https://custom.relay.local");

    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/api/health")) {
        return jsonRes({ status: "ok", auth_configured: true, relay_enabled: true });
      }
      if (url.endsWith("/api/auth/me")) return jsonRes({ subject: "operator" });
      if (url.endsWith("/api/profiles")) return jsonRes({ profiles: ["jav"] });
      if (url.endsWith("/api/profiles/jav/urls")) return jsonRes({ profile: "jav", urls: [] });
      if (url.endsWith("/api/profiles/jav/config")) return jsonRes({ profile: "jav", source: "default", config: {} });
      if (url.endsWith("/api/profiles/jav/scans")) return jsonRes({ profile: "jav", jobs: [] });
      return jsonRes({ error: "not_found" }, 404);
    });

    const client = createAuthenticatedClient(fetchMock);
    render(<WebCheackerConsole client={client} />);

    // relay_enabled=true の場合、Sync: API直結 ではなくリレー同期モードへ入る
    expect(await screen.findByText("監視対象 URL が登録されていません")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText("Sync: API直結")).not.toBeInTheDocument();
    });
  });

  it("urlHostLabel はホスト名を返し、解析できないURLは元の文字列を返す", () => {
    expect(urlHostLabel("https://example.com/news?page=2")).toBe("example.com");
    expect(urlHostLabel("not a url")).toBe("not a url");
  });

  it("meta[name=wcm-base-path] からサブパス識別子のベースURLを解決できる", () => {
    expect(resolveApiBaseUrl(undefined)).toBe("");
    const meta = document.createElement("meta");
    meta.name = "wcm-base-path";
    meta.content = "/web-checker/";
    document.head.appendChild(meta);
    try {
      expect(resolveApiBaseUrl(undefined)).toBe("/web-checker");
      expect(resolveApiBaseUrl("https://example.ts.net/custom/")).toBe("https://example.ts.net/custom");
      const subpathClient = new OpsApiClient({
        baseUrl: resolveApiBaseUrl(undefined),
        tokenStore: createMemoryTokenStore(),
      });
      expect(subpathClient.buildUrl("/api/health")).toBe("/web-checker/api/health");
      expect(resolveRelayUrl(undefined, true, subpathClient)).toBe("/web-checker/relay");
    } finally {
      meta.remove();
    }
  });

  it("resolveApiBaseUrl は明示指定を優先し、空文字指定や空の meta はルート扱いにする", () => {
    expect(resolveApiBaseUrl("")).toBe("");
    expect(resolveApiBaseUrl("/ops///")).toBe("/ops");

    const meta = document.createElement("meta");
    meta.name = "wcm-base-path";
    meta.content = "";
    document.head.appendChild(meta);
    try {
      // サーバーがルート配信時に埋め込む content="" は空のベース URL になる
      expect(resolveApiBaseUrl(undefined)).toBe("");

      meta.content = "/web-checker";
      // 空文字の明示指定（VITE_API_BASE_URL="" 相当）は未指定扱いで meta にフォールバックする
      expect(resolveApiBaseUrl("")).toBe("/web-checker");
      expect(resolveApiBaseUrl("/explicit/")).toBe("/explicit");
    } finally {
      meta.remove();
    }
  });

  it("サブパス配信時もログイン API をサブパス配下へ送信する", async () => {
    const meta = document.createElement("meta");
    meta.name = "wcm-base-path";
    meta.content = "/web-checker";
    document.head.appendChild(meta);
    const calledUrls: string[] = [];
    const fetchImpl = vi.fn<typeof fetch>(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      calledUrls.push(url);
      if (url.endsWith("/api/health")) {
        return jsonRes({ status: "ok", auth_configured: true, relay_enabled: false });
      }
      return jsonRes({ error: "unauthorized" }, 401);
    });
    try {
      const client = new OpsApiClient({
        baseUrl: resolveApiBaseUrl(undefined),
        tokenStore: createMemoryTokenStore(),
        fetchImpl,
      });
      render(<WebCheackerConsole client={client} />);
      await waitFor(() => expect(calledUrls.length).toBeGreaterThan(0));
      expect(calledUrls.every((url) => url.startsWith("/web-checker/api/"))).toBe(true);
    } finally {
      meta.remove();
    }
  });
});
