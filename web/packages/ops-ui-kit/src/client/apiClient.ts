/** 汎用 API クライアント・Bearer トークン保持・認証付き画像取得。 */

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly body: unknown;

  constructor(status: number, code: string, message: string, body: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

export interface TokenStore {
  getToken(): string | null;
  setToken(token: string): void;
  clearToken(): void;
}

export function createLocalTokenStore(storageKey = "ops_ui_auth_token"): TokenStore {
  return {
    getToken() {
      try {
        return window.localStorage.getItem(storageKey);
      } catch {
        return null;
      }
    },
    setToken(token: string) {
      try {
        window.localStorage.setItem(storageKey, token);
      } catch {
        // ストレージ制限環境では無視
      }
    },
    clearToken() {
      try {
        window.localStorage.removeItem(storageKey);
      } catch {
        // 無視
      }
    },
  };
}

export function createMemoryTokenStore(initialToken: string | null = null): TokenStore {
  let token = initialToken;
  return {
    getToken: () => token,
    setToken: (next) => {
      token = next;
    },
    clearToken: () => {
      token = null;
    },
  };
}

export interface OpsApiClientOptions {
  baseUrl?: string;
  tokenStore?: TokenStore;
  fetchImpl?: typeof fetch;
  onUnauthorized?: () => void;
}

export interface HealthResponse {
  status: string;
  auth_configured: boolean;
  relay_enabled?: boolean;
}

export interface LoginResponse {
  token: string;
  token_type: string;
  expires_at: number;
}

export class OpsApiClient {
  readonly baseUrl: string;
  readonly tokenStore: TokenStore;
  private readonly fetchImpl: typeof fetch;
  private onUnauthorized?: () => void;

  constructor(options: OpsApiClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? "").replace(/\/+$/, "");
    this.tokenStore = options.tokenStore ?? createLocalTokenStore();
    this.fetchImpl = options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
    this.onUnauthorized = options.onUnauthorized;
  }

  setUnauthorizedHandler(handler: (() => void) | undefined): void {
    this.onUnauthorized = handler;
  }

  buildUrl(path: string): string {
    const normalized = path.startsWith("/") ? path : `/${path}`;
    return `${this.baseUrl}${normalized}`;
  }

  async requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    if (!headers.has("Content-Type") && init.body !== undefined) {
      headers.set("Content-Type", "application/json");
    }
    const token = this.tokenStore.getToken();
    if (token && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${token}`);
    }

    const res = await this.fetchImpl(this.buildUrl(path), { ...init, headers });
    const text = await res.text();
    let parsed: unknown = null;
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = text;
      }
    }

    if (!res.ok) {
      if (res.status === 401) {
        this.tokenStore.clearToken();
        this.onUnauthorized?.();
      }
      const errObj = typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>) : {};
      const code = typeof errObj.error === "string" ? errObj.error : `http_${res.status}`;
      const message = typeof errObj.message === "string" ? errObj.message : `Request failed (${res.status})`;
      throw new ApiError(res.status, code, message, parsed);
    }

    return parsed as T;
  }

  async fetchObjectUrl(path: string, signal?: AbortSignal): Promise<string> {
    const headers = new Headers();
    const token = this.tokenStore.getToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    const res = await this.fetchImpl(this.buildUrl(path), { headers, signal });
    if (!res.ok) {
      if (res.status === 401) {
        this.tokenStore.clearToken();
        this.onUnauthorized?.();
      }
      throw new ApiError(res.status, `http_${res.status}`, `Failed to load binary (${res.status})`);
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  }
}
