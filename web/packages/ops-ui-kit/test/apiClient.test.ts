import { describe, expect, it, vi } from "vitest";
import { ApiError, OpsApiClient, createMemoryTokenStore } from "../src/client/apiClient.js";

describe("OpsApiClient", () => {
  it("Bearer トークンを自動付与し、401 時にトークン破棄とハンドラ呼出を行う", async () => {
    const tokenStore = createMemoryTokenStore("tok-abc");
    const onUnauthorized = vi.fn();
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ error: "unauthorized", message: "Expired" }), { status: 401 }),
      );

    const client = new OpsApiClient({
      baseUrl: "http://127.0.0.1:8080",
      tokenStore,
      fetchImpl: fetchMock,
      onUnauthorized,
    });

    const okRes = await client.requestJson<{ ok: boolean }>("/api/profiles");
    expect(okRes.ok).toBe(true);
    const firstHeaders = new Headers(fetchMock.mock.calls[0]?.[1]?.headers);
    expect(firstHeaders.get("Authorization")).toBe("Bearer tok-abc");

    await expect(client.requestJson("/api/profiles")).rejects.toMatchObject({
      status: 401,
      code: "unauthorized",
    });
    expect(tokenStore.getToken()).toBeNull();
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("非 JSON エラー時も ApiError を送出する", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(new Response("Gateway Error", { status: 502 }));
    const client = new OpsApiClient({
      tokenStore: createMemoryTokenStore(),
      fetchImpl: fetchMock,
    });

    await expect(client.requestJson("/api/health")).rejects.toBeInstanceOf(ApiError);
  });
});
