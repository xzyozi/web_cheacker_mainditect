import type {
  AppendEventsStoreInput,
  AppendEventsStoreResult,
  CommitControlInput,
  CommitControlResult,
  PersistedRoomState,
  RelayStorePort,
  RoomKey,
} from "@csu/relay";

export type RelayStoreTokenProvider =
  | string
  | (() => string | undefined | Promise<string | undefined>);

export interface HttpRelayStoreOptions {
  readonly apiBaseUrl: string;
  readonly authToken?: RelayStoreTokenProvider;
  readonly fetch?: typeof fetch;
}

interface SerializedRoomKey {
  readonly tenantId: string | null;
  readonly roomId: string;
}

function serializeRoom(room: RoomKey): SerializedRoomKey {
  return {
    tenantId: room.tenantId ?? null,
    roomId: room.roomId,
  };
}

function deserializeRoom(raw: {
  readonly tenantId?: string | null;
  readonly roomId: string;
}): RoomKey {
  return {
    tenantId: raw.tenantId ?? undefined,
    roomId: raw.roomId,
  };
}

/**
 * Python Web API (`/api/relay-store/...`) 経由で SQLite 永続化を行う `RelayStorePort` 実装。
 */
export class HttpRelayStore implements RelayStorePort {
  private readonly baseUrl: string;
  private readonly authToken: RelayStoreTokenProvider | undefined;
  private readonly fetchImpl: typeof fetch;

  constructor(options: HttpRelayStoreOptions) {
    this.baseUrl = options.apiBaseUrl.replace(/\/+$/, "");
    this.authToken = options.authToken;
    this.fetchImpl = options.fetch ?? ((input, init) => globalThis.fetch(input, init));
  }

  async createRoom(room: RoomKey): Promise<void> {
    await this.postJson<{ ok: boolean }>("/api/relay-store/rooms/create", serializeRoom(room));
  }

  async getRoom(room: RoomKey): Promise<PersistedRoomState | undefined> {
    const res = await this.postJson<{ room: PersistedRoomState | null }>(
      "/api/relay-store/rooms/get",
      serializeRoom(room),
    );
    return res.room ?? undefined;
  }

  async getControlResponse(params: {
    readonly room: RoomKey;
    readonly requestId: string;
    readonly now: number;
  }): Promise<number | undefined> {
    const res = await this.postJson<{ controlSeq: number | null }>(
      "/api/relay-store/control-responses/get",
      {
        room: serializeRoom(params.room),
        requestId: params.requestId,
        now: params.now,
      },
    );
    return typeof res.controlSeq === "number" ? res.controlSeq : undefined;
  }

  async commitControl(input: CommitControlInput): Promise<CommitControlResult> {
    return await this.postJson<CommitControlResult>("/api/relay-store/control/commit", {
      room: serializeRoom(input.room),
      expectedControlSeq: input.expectedControlSeq,
      expectedHolderId: input.expectedHolderId,
      expectedLeaseExpiresAt: input.expectedLeaseExpiresAt,
      nextControlSeq: input.nextControlSeq,
      nextControl: input.nextControl,
      nextLeaseExpiresAt: input.nextLeaseExpiresAt,
      ...(input.idempotency !== undefined ? { idempotency: input.idempotency } : {}),
      now: input.now,
    });
  }

  async appendEvents(input: AppendEventsStoreInput): Promise<AppendEventsStoreResult> {
    return await this.postJson<AppendEventsStoreResult>("/api/relay-store/events/append", {
      room: serializeRoom(input.room),
      expectedControlSeq: input.expectedControlSeq,
      targetId: input.targetId,
      events: input.events,
    });
  }

  async listExpiredLeaseRooms(now: number): Promise<readonly RoomKey[]> {
    const res = await this.postJson<{
      rooms: readonly { readonly tenantId?: string | null; readonly roomId: string }[];
    }>("/api/relay-store/leases/expired", { now });
    return res.rooms.map(deserializeRoom);
  }

  async nextLeaseExpiry(): Promise<number | null> {
    const res = await this.postJson<{ nextExpiry: number | null }>(
      "/api/relay-store/leases/next-expiry",
      {},
    );
    return res.nextExpiry ?? null;
  }

  private async resolveToken(): Promise<string | undefined> {
    if (this.authToken === undefined) {
      return undefined;
    }
    const resolved =
      typeof this.authToken === "function" ? await this.authToken() : this.authToken;
    return typeof resolved === "string" && resolved.length > 0 ? resolved : undefined;
  }

  private async postJson<T>(path: string, body: unknown): Promise<T> {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    const token = await this.resolveToken();
    if (token !== undefined) {
      headers.Authorization = `Bearer ${token}`;
    }

    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    const text = await response.text();
    if (!response.ok) {
      throw new Error(`RelayStore request failed (${response.status} ${path}): ${text}`);
    }
    return JSON.parse(text) as T;
  }
}
