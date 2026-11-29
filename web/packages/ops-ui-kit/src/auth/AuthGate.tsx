import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, type HealthResponse, type LoginResponse, type OpsApiClient } from "../client/apiClient.js";

export interface AuthGateProps {
  client: OpsApiClient;
  title: string;
  subtitle?: string;
  children: (ctx: {
    authEnabled: boolean;
    relayEnabled: boolean;
    subject: string;
    logout: () => void;
  }) => ReactNode;
}

type AuthMode = "password" | "token";

export function AuthGate({ client, title, subtitle, children }: AuthGateProps) {
  const [status, setStatus] = useState<"checking" | "authenticated" | "login_required">("checking");
  const [authEnabled, setAuthEnabled] = useState(true);
  const [relayEnabled, setRelayEnabled] = useState(false);
  const [subject, setSubject] = useState("operator");
  const [mode, setMode] = useState<AuthMode>("password");
  const [secretInput, setSecretInput] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const checkAuth = useCallback(async () => {
    setStatus("checking");
    setErrorMsg(null);
    try {
      const health = await client.requestJson<HealthResponse>("/api/health");
      setRelayEnabled(Boolean(health.relay_enabled));
      if (!health.auth_configured) {
        setAuthEnabled(false);
        setSubject("local-dev");
        setStatus("authenticated");
        return;
      }
      setAuthEnabled(true);
      if (!client.tokenStore.getToken()) {
        setStatus("login_required");
        return;
      }
      const me = await client.requestJson<{ subject: string }>("/api/auth/me");
      setSubject(me.subject);
      setStatus("authenticated");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        client.tokenStore.clearToken();
        setStatus("login_required");
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : "サーバーへ接続できません");
      setStatus("login_required");
    }
  }, [client]);

  useEffect(() => {
    client.setUnauthorizedHandler(() => {
      setStatus("login_required");
    });
    void checkAuth();
    return () => {
      client.setUnauthorizedHandler(undefined);
    };
  }, [checkAuth, client]);

  const logout = useCallback(() => {
    client.tokenStore.clearToken();
    setSecretInput("");
    setStatus("login_required");
  }, [client]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = secretInput.trim();
    if (!trimmed) {
      setErrorMsg("パスワードまたはトークンを入力してください");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      if (mode === "password") {
        const res = await client.requestJson<LoginResponse>("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({ password: trimmed }),
        });
        client.tokenStore.setToken(res.token);
      } else {
        client.tokenStore.setToken(trimmed);
      }
      const me = await client.requestJson<{ subject: string }>("/api/auth/me");
      setSubject(me.subject);
      setSecretInput("");
      setStatus("authenticated");
    } catch (err) {
      client.tokenStore.clearToken();
      if (err instanceof ApiError && err.code === "login_disabled") {
        setMode("token");
        setErrorMsg("このサーバーは静的トークン認証のみ有効です。Bearer トークンを入力してください。");
      } else if (err instanceof ApiError && err.status === 401) {
        setErrorMsg("認証に失敗しました。入力値を確認してください。");
      } else {
        setErrorMsg(err instanceof Error ? err.message : "認証エラーが発生しました");
      }
    } finally {
      setSubmitting(false);
    }
  };

  if (status === "checking") {
    return (
      <div className="ops-auth-center">
        <div className="ops-card ops-auth-card">
          <p style={{ margin: 0, textAlign: "center" }}>接続状態を確認しています...</p>
        </div>
      </div>
    );
  }

  if (status === "login_required") {
    return (
      <div className="ops-auth-center">
        <form className="ops-card ops-auth-card" onSubmit={handleSubmit}>
          <h1 style={{ margin: "0 0 4px", fontSize: 20 }}>{title}</h1>
          {subtitle && <p style={{ margin: "0 0 16px", fontSize: 13, color: "var(--ops-muted)" }}>{subtitle}</p>}

          <div style={{ display: "flex", gap: 8, marginBottom: 14 }}>
            <button
              type="button"
              className={`ops-btn ${mode === "password" ? "ops-btn-primary" : ""}`}
              onClick={() => setMode("password")}
              style={{ flex: 1 }}
            >
              パスワード
            </button>
            <button
              type="button"
              className={`ops-btn ${mode === "token" ? "ops-btn-primary" : ""}`}
              onClick={() => setMode("token")}
              style={{ flex: 1 }}
            >
              API トークン
            </button>
          </div>

          {errorMsg && <div className="ops-alert ops-alert-error">{errorMsg}</div>}

          <div className="ops-field" style={{ marginBottom: 14 }}>
            <label htmlFor="ops-auth-secret">{mode === "password" ? "ログインパスワード" : "Bearer トークン"}</label>
            <input
              id="ops-auth-secret"
              type="password"
              className="ops-input"
              value={secretInput}
              onChange={(e) => setSecretInput(e.target.value)}
              placeholder={mode === "password" ? "WCM_AUTH_PASSWORD" : "WCM_AUTH_TOKEN"}
              autoFocus
            />
          </div>

          <button type="submit" className="ops-btn ops-btn-primary" style={{ width: "100%" }} disabled={submitting}>
            {submitting ? "確認中..." : "ログイン"}
          </button>
        </form>
      </div>
    );
  }

  return <>{children({ authEnabled, relayEnabled, subject, logout })}</>;
}
