import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AuthGate } from "../src/auth/AuthGate.js";
import { OpsApiClient, createMemoryTokenStore } from "../src/client/apiClient.js";

describe("AuthGate", () => {
  it("auth_configured=false の場合でも無認証通過させずフェイルクローズする", async () => {
    const tokenStore = createMemoryTokenStore();
    tokenStore.setToken("stale-tok");
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ status: "ok", auth_configured: false }), { status: 200 }));
    const client = new OpsApiClient({ tokenStore, fetchImpl: fetchMock });

    render(
      <AuthGate client={client} title="Console">
        {({ subject }) => <div>Authorized: {subject}</div>}
      </AuthGate>,
    );

    expect(
      await screen.findByText("サーバー側の認証設定が無効なため利用できません（フェイルクローズ）。"),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Authorized:/)).not.toBeInTheDocument();
    expect(tokenStore.getToken()).toBeNull();
  });

  it("パスワードログイン後にトークンを保存して子要素を描画する", async () => {
    const tokenStore = createMemoryTokenStore();
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(JSON.stringify({ status: "ok", auth_configured: true }), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ token: "signed-tok", token_type: "Bearer", expires_at: 9999999999 }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify({ subject: "operator" }), { status: 200 }));

    const client = new OpsApiClient({ tokenStore, fetchImpl: fetchMock });

    render(
      <AuthGate client={client} title="Console">
        {({ subject }) => <div>Welcome {subject}</div>}
      </AuthGate>,
    );

    const input = await screen.findByLabelText("ログインパスワード");
    fireEvent.change(input, { target: { value: "secret-pass" } });
    fireEvent.click(screen.getByRole("button", { name: "ログイン" }));

    await waitFor(() => {
      expect(screen.getByText("Welcome operator")).toBeInTheDocument();
    });
    expect(tokenStore.getToken()).toBe("signed-tok");
  });
});
