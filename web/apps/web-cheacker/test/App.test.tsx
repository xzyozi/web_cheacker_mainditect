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
    let config: Record<string, Record<string, unknown>> = {
      scan: { worker_threads: 2, timeout_per_url: 60 },
      notification: { type: "none" },
      screenshot: { enabled: true },
    };
    let sections: Record<string, { source: string; revision: number | null }> = {
      scan: { source: "profile", revision: 3 },
      notification: { source: "common", revision: null },
      screenshot: { source: "common", revision: null },
    };
    const patchBodies: unknown[] = [];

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
        return jsonRes({ profile: "jav", source: "profile", config, sections });
      }
      if (url.endsWith("/api/profiles/jav/config") && method === "PATCH") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as {
          sections: Record<string, { revision: number | null; value: Record<string, unknown> }>;
        };
        patchBodies.push(parsed);
        for (const [name, entry] of Object.entries(parsed.sections)) {
          config = { ...config, [name]: entry.value };
          sections = { ...sections, [name]: { source: "profile", revision: (entry.revision ?? 0) + 1 } };
        }
        return jsonRes({ profile: "jav", source: "profile", config, sections });
      }
      if (url.endsWith("/api/profiles/jav/config") && method === "PUT") {
        return jsonRes({ error: "method_not_allowed" }, 405);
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
    // 変えた節（scan）だけを、読み込んだ版番号つきで PATCH する。PUT は使わない
    expect(patchBodies).toEqual([
      { sections: { scan: { revision: 3, value: { worker_threads: 4, timeout_per_url: 60 } } } },
    ]);
    expect(sections.scan?.revision).toBe(4);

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

  it("設定の保存が 409（版番号の衝突）になったら最新を読み直し、新しい版番号で保存し直せる", async () => {
    let remoteChanged = false;
    const patchBodies: Array<{ sections: Record<string, { revision: number | null; value: Record<string, unknown> }> }> =
      [];

    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";

      if (url.endsWith("/api/health")) return jsonRes({ status: "ok", auth_configured: true });
      if (url.endsWith("/api/auth/me")) return jsonRes({ subject: "operator" });
      if (url.endsWith("/api/profiles")) return jsonRes({ profiles: ["jav"] });
      if (url.endsWith("/api/profiles/jav/urls")) return jsonRes({ profile: "jav", urls: [] });
      if (url.endsWith("/api/profiles/jav/scans")) return jsonRes({ profile: "jav", jobs: [] });
      if (url.endsWith("/api/profiles/jav/config") && method === "GET") {
        return jsonRes({
          profile: "jav",
          source: "profile",
          config: { scan: { worker_threads: remoteChanged ? 8 : 2, timeout_per_url: 60 } },
          sections: { scan: { source: "profile", revision: remoteChanged ? 4 : 3 } },
        });
      }
      if (url.endsWith("/api/profiles/jav/config") && method === "PATCH") {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as (typeof patchBodies)[number];
        patchBodies.push(parsed);
        if (!remoteChanged) {
          // 画面が読み込んだ後に、他の端末が scan 節を書き換えた
          remoteChanged = true;
          return jsonRes(
            {
              error: "revision_conflict",
              profile: "jav",
              sections: {
                scan: { value: { worker_threads: 8, timeout_per_url: 60 }, source: "profile", revision: 4 },
              },
            },
            409,
          );
        }
        return jsonRes({
          profile: "jav",
          source: "profile",
          config: { scan: parsed.sections.scan?.value },
          sections: { scan: { source: "profile", revision: 5 } },
        });
      }
      return jsonRes({ error: "not_found" }, 404);
    });

    render(<WebCheackerConsole client={createAuthenticatedClient(fetchMock)} />);

    fireEvent.click((await screen.findAllByRole("button", { name: "設定 (config.yaml)" }))[0]!);
    const workerInput = await screen.findByLabelText("同時スキャン数 (worker_threads)");
    expect(workerInput).toHaveValue(2);

    // 変更なしで保存しても、PATCH は送らない
    fireEvent.click(screen.getByRole("button", { name: "設定を保存" }));
    await waitFor(() => {
      expect(screen.getByText("設定を保存しました")).toBeInTheDocument();
    });
    expect(patchBodies).toHaveLength(0);

    // 古い版番号（3）で保存 → 409 → 他の端末の値（8）を読み直す
    fireEvent.change(screen.getByLabelText("同時スキャン数 (worker_threads)"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "設定を保存" }));
    expect(await screen.findByText(/他の端末で設定が変更されていました/)).toBeInTheDocument();
    expect(patchBodies[0]?.sections.scan?.revision).toBe(3);
    await waitFor(() => {
      expect(screen.getByLabelText("同時スキャン数 (worker_threads)")).toHaveValue(8);
    });

    // 読み直した版番号（4）で保存し直すと成功する
    fireEvent.change(screen.getByLabelText("同時スキャン数 (worker_threads)"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "設定を保存" }));
    await waitFor(() => {
      expect(screen.getByText("設定を保存しました")).toBeInTheDocument();
    });
    expect(patchBodies[1]?.sections.scan).toEqual({ revision: 4, value: { worker_threads: 5, timeout_per_url: 60 } });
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

  it("実行中のスキャンを取り消すと、POST /api/scans/{id}/cancel を呼び、一覧が「取り消されました」になる", async () => {
    let jobStatus = "running";
    const cancelCalls: string[] = [];
    const jobOf = () => ({
      id: "job-a/b",
      profile: "jav",
      status: jobStatus,
      trigger_source: "web",
      started_at: "2026-12-07T00:00:00Z",
      heartbeat_at: "2026-12-07T00:00:10Z",
      finished_at: jobStatus === "running" ? "" : "2026-12-07T00:01:00Z",
      exit_code: null,
      error_message: jobStatus === "cancelled" ? "Scan job cancelled via the API." : "",
      summary: {},
    });
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/health")) return jsonRes({ status: "ok", auth_configured: true });
      if (url.endsWith("/api/auth/me")) return jsonRes({ subject: "operator" });
      if (url.endsWith("/api/profiles")) return jsonRes({ profiles: ["jav"] });
      if (url.endsWith("/api/profiles/jav/urls")) return jsonRes({ profile: "jav", urls: [] });
      if (url.endsWith("/api/profiles/jav/config")) {
        return jsonRes({ profile: "jav", source: "default", config: {}, sections: {} });
      }
      if (url.endsWith("/api/profiles/jav/scans") && method === "GET") {
        return jsonRes({ profile: "jav", jobs: [jobOf()] });
      }
      if (url.includes("/api/scans/") && url.endsWith("/cancel") && method === "POST") {
        cancelCalls.push(url);
        jobStatus = "cancelled";
        return jsonRes({ job: jobOf() });
      }
      return jsonRes({ error: "not_found" }, 404);
    });

    render(<WebCheackerConsole client={createAuthenticatedClient(fetchMock)} />);
    fireEvent.click((await screen.findAllByRole("button", { name: "スキャン実行・履歴" }))[0]!);

    fireEvent.click(await screen.findByRole("button", { name: "取り消し" }));

    // ジョブ ID に使えない文字（/）も、パスを壊さないようにエンコードして送る
    await waitFor(() => {
      expect(cancelCalls).toEqual(["/api/scans/job-a%2Fb/cancel"]);
    });
    expect(await screen.findByText("取り消されました")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "取り消し" })).not.toBeInTheDocument();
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
