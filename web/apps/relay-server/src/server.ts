import {
  AsyncRelayCore,
  type AsyncRelayOptions,
  RelayError,
  type RelayAuthRequest,
  type RelayAuthenticator,
  type RelayHandlerTarget,
  type RelayPrincipal,
  type RelayRequestContext,
  type RelayServer,
  type RelayServerOptions,
  startRelayServer,
} from "@csu/relay";
import { HttpRelayStore, type RelayStoreTokenProvider } from "./httpRelayStore.js";

async function withAutoCreateRoom<T>(
  core: AsyncRelayCore,
  roomId: string,
  context: RelayRequestContext | undefined,
  fn: () => Promise<T>,
): Promise<T> {
  try {
    return await fn();
  } catch (error) {
    if (error instanceof RelayError && error.code === "ROOM_NOT_FOUND") {
      const tenantId = context?.principal?.tenantId ?? context?.tenantId;
      await core.createRoom(roomId, tenantId !== undefined ? { tenantId } : {});
      return await fn();
    }
    throw error;
  }
}

/**
 * 初回アクセス時に SQLite へ Room を自動作成する `RelayHandlerTarget` ラッパ。
 * 認可・Envelope 検証後の `ROOM_NOT_FOUND` のみを契機に作成するため、不正リクエストでは作成されない。
 */
export function createAutoCreateRelayTarget(core: AsyncRelayCore): RelayHandlerTarget {
  return {
    tick: () => core.tick(),
    nextExpiry: () => core.nextExpiry(),
    getControl: (roomId, request, env, context) =>
      withAutoCreateRoom(core, roomId, context, () => core.getControl(roomId, request, env, context)),
    pushEvents: (roomId, request, env, context) =>
      withAutoCreateRoom(core, roomId, context, () => core.pushEvents(roomId, request, env, context)),
    connect: (roomId, request, listener, env, context) =>
      withAutoCreateRoom(core, roomId, context, () => core.connect(roomId, request, listener, env, context)),
    presence: (roomId, request, env, context) =>
      withAutoCreateRoom(core, roomId, context, () => core.presence(roomId, request, env, context)),
    lease: (roomId, request, env, context) =>
      withAutoCreateRoom(core, roomId, context, () => core.lease(roomId, request, env, context)),
    changeControl: (roomId, request, env, context) =>
      withAutoCreateRoom(core, roomId, context, () => core.changeControl(roomId, request, env, context)),
  };
}

export interface PythonAuthenticatorOptions {
  readonly apiBaseUrl: string;
  readonly fetch?: typeof fetch;
}

/**
 * Python Web API の `/api/auth/me` を用いて Bearer / SSE query トークンを検証する認証フック。
 */
export function createPythonAuthenticator(options: PythonAuthenticatorOptions): RelayAuthenticator {
  const baseUrl = options.apiBaseUrl.replace(/\/+$/, "");
  const fetchImpl = options.fetch ?? ((input, init) => globalThis.fetch(input, init));

  return async (request: RelayAuthRequest): Promise<RelayPrincipal | null> => {
    const headers: Record<string, string> = {};
    if (request.token !== undefined && request.token.length > 0) {
      headers.Authorization = `Bearer ${request.token}`;
    }
    let response: Response;
    try {
      response = await fetchImpl(`${baseUrl}/api/auth/me`, {
        method: "GET",
        headers,
      });
    } catch {
      return null;
    }
    if (!response.ok) {
      return null;
    }
    try {
      const data = (await response.json()) as { subject?: unknown };
      if (typeof data.subject !== "string" || data.subject.length === 0) {
        return null;
      }
      return { subject: data.subject };
    } catch {
      return null;
    }
  };
}

export interface CreateWcmRelayServerOptions extends Omit<RelayServerOptions, "authenticate"> {
  readonly apiBaseUrl: string;
  readonly storeAuthToken?: RelayStoreTokenProvider;
  readonly autoCreateRooms?: boolean;
  readonly fetch?: typeof fetch;
  readonly relayOptions?: Omit<AsyncRelayOptions, "store">;
  readonly authenticate?: RelayAuthenticator;
}

export interface WcmRelayServer extends RelayServer {
  readonly core: AsyncRelayCore;
  readonly store: HttpRelayStore;
}

/**
 * `HttpRelayStore` + `AsyncRelayCore` + `startRelayServer` を統合起動する。
 */
export async function createWcmRelayServer(
  options: CreateWcmRelayServerOptions,
): Promise<WcmRelayServer> {
  const store = new HttpRelayStore({
    apiBaseUrl: options.apiBaseUrl,
    authToken: options.storeAuthToken,
    fetch: options.fetch,
  });
  const core = new AsyncRelayCore({
    ...options.relayOptions,
    store,
  });
  const target: RelayHandlerTarget =
    options.autoCreateRooms !== false ? createAutoCreateRelayTarget(core) : core;
  const authenticate =
    options.authenticate ??
    createPythonAuthenticator({
      apiBaseUrl: options.apiBaseUrl,
      fetch: options.fetch,
    });

  const server = await startRelayServer(target, {
    host: options.host ?? "127.0.0.1",
    port: options.port ?? 8787,
    createServer: options.createServer,
    now: options.now ?? options.relayOptions?.now,
    maxBodyBytes: options.maxBodyBytes,
    corsOrigin: options.corsOrigin,
    allowCredentials: options.allowCredentials,
    authenticate,
    expiryRetryDelayMs: options.expiryRetryDelayMs,
    onInternalError: options.onInternalError,
  });

  return {
    port: server.port,
    baseUrl: server.baseUrl,
    close: () => server.close(),
    core,
    store,
  };
}
