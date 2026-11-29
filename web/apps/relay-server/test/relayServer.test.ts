import {
  AsyncRelayCore,
  type IncomingRequest,
  InMemoryRelayStore,
  type ServerResponseLike,
  createRelayHandler,
} from "@csu/relay";
import { describe, expect, it, vi } from "vitest";
import {
  HttpRelayStore,
  createAutoCreateRelayTarget,
  createPythonAuthenticator,
} from "../src/index.js";

function createEmitter() {
  const listeners = new Map<string, Set<(...args: unknown[]) => void>>();
  return {
    on(event: string, listener: (...args: unknown[]) => void) {
      let set = listeners.get(event);
      if (!set) {
        set = new Set();
        listeners.set(event, set);
      }
      set.add(listener);
    },
    removeListener(event: string, listener: (...args: unknown[]) => void) {
      listeners.get(event)?.delete(listener);
    },
    emit(event: string, ...args: unknown[]) {
      for (const listener of [...(listeners.get(event) ?? [])]) {
        listener(...args);
      }
    },
  };
}

function createMockReq(options: {
  method: string;
  url: string;
  headers?: Record<string, string>;
  body?: unknown;
}): IncomingRequest {
  const emitter = createEmitter();
  let bodyScheduled = false;
  const req: IncomingRequest = {
    method: options.method,
    url: options.url,
    headers: options.headers ?? {},
    on: (event, listener) => {
      emitter.on(event, listener);
      if (
        event === "end" &&
        !bodyScheduled &&
        options.method !== "GET" &&
        options.method !== "OPTIONS"
      ) {
        bodyScheduled = true;
        queueMicrotask(() => {
          if (options.body !== undefined) {
            emitter.emit("data", JSON.stringify(options.body));
          }
          emitter.emit("end");
        });
      }
    },
    removeListener: (event, listener) => emitter.removeListener(event, listener),
    resume: () => {},
  };
  return req;
}

function createMockRes() {
  const emitter = createEmitter();
  const headers: Record<string, string> = {};
  const chunks: string[] = [];
  let ended = false;
  let resolveDone!: () => void;
  const done = new Promise<void>((resolve) => {
    resolveDone = resolve;
  });

  const res: ServerResponseLike & {
    readonly headers: Record<string, string>;
    readonly chunks: string[];
    readonly done: Promise<void>;
    emitClose: () => void;
  } = {
    statusCode: 200,
    get writableEnded() {
      return ended;
    },
    headers,
    chunks,
    done,
    setHeader(name, value) {
      headers[name.toLowerCase()] = String(value);
    },
    writeHead(status, extraHeaders) {
      res.statusCode = status;
      if (extraHeaders) {
        for (const [k, v] of Object.entries(extraHeaders)) {
          headers[k.toLowerCase()] = v;
        }
      }
    },
    write(chunk) {
      chunks.push(chunk);
      return true;
    },
    end(chunk) {
      if (chunk !== undefined) {
        chunks.push(chunk);
      }
      ended = true;
      resolveDone();
    },
    on: (event, listener) => emitter.on(event, listener),
    removeListener: (event, listener) => emitter.removeListener(event, listener),
    emitClose: () => emitter.emit("close"),
  };
  return res;
}

function createMemoryBridgeFetch(backing: InMemoryRelayStore, validToken: string): typeof fetch {
  return vi.fn<typeof fetch>(async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();
    const headers = new Headers(init?.headers);
    const auth = headers.get("Authorization");

    if (url.endsWith("/api/auth/me")) {
      if (auth === `Bearer ${validToken}`) {
        return new Response(JSON.stringify({ subject: "operator" }), { status: 200 });
      }
      return new Response(JSON.stringify({ error: "unauthorized" }), { status: 401 });
    }

    if (auth !== `Bearer ${validToken}`) {
      return new Response(JSON.stringify({ error: "unauthorized" }), { status: 401 });
    }

    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
    const toRoom = (raw: Record<string, unknown>) => ({
      tenantId: typeof raw.tenantId === "string" ? raw.tenantId : undefined,
      roomId: String(raw.roomId ?? ""),
    });

    if (url.endsWith("/api/relay-store/rooms/create")) {
      backing.createRoom(toRoom(body));
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    if (url.endsWith("/api/relay-store/rooms/get")) {
      const room = backing.getRoom(toRoom(body));
      return new Response(JSON.stringify({ room: room ?? null }), { status: 200 });
    }
    if (url.endsWith("/api/relay-store/control-responses/get")) {
      const seq = backing.getControlResponse({
        room: toRoom(body.room as Record<string, unknown>),
        requestId: String(body.requestId),
        now: Number(body.now),
      });
      return new Response(JSON.stringify({ controlSeq: seq ?? null }), { status: 200 });
    }
    if (url.endsWith("/api/relay-store/control/commit")) {
      const result = backing.commitControl({
        room: toRoom(body.room as Record<string, unknown>),
        expectedControlSeq: body.expectedControlSeq as number,
        expectedHolderId: (body.expectedHolderId as string | null) ?? null,
        expectedLeaseExpiresAt: (body.expectedLeaseExpiresAt as number | null) ?? null,
        nextControlSeq: body.nextControlSeq as number,
        nextControl: body.nextControl as Parameters<InMemoryRelayStore["commitControl"]>[0]["nextControl"],
        nextLeaseExpiresAt: (body.nextLeaseExpiresAt as number | null) ?? null,
        idempotency: body.idempotency as Parameters<InMemoryRelayStore["commitControl"]>[0]["idempotency"],
        now: body.now as number,
      });
      return new Response(JSON.stringify(result), { status: 200 });
    }
    if (url.endsWith("/api/relay-store/events/append")) {
      const result = backing.appendEvents({
        room: toRoom(body.room as Record<string, unknown>),
        expectedControlSeq: body.expectedControlSeq as number,
        targetId: body.targetId as string,
        events: body.events as Parameters<InMemoryRelayStore["appendEvents"]>[0]["events"],
      });
      return new Response(JSON.stringify(result), { status: 200 });
    }
    if (url.endsWith("/api/relay-store/leases/expired")) {
      const rooms = backing.listExpiredLeaseRooms(Number(body.now));
      return new Response(JSON.stringify({ rooms }), { status: 200 });
    }
    if (url.endsWith("/api/relay-store/leases/next-expiry")) {
      return new Response(JSON.stringify({ nextExpiry: backing.nextLeaseExpiry() }), { status: 200 });
    }

    return new Response(JSON.stringify({ error: "not_found" }), { status: 404 });
  });
}

describe("HttpRelayStore", () => {
  it("calls /api/relay-store endpoints with Bearer token and maps responses", async () => {
    const backing = new InMemoryRelayStore();
    const fetchMock = createMemoryBridgeFetch(backing, "secret-token");
    const store = new HttpRelayStore({
      apiBaseUrl: "http://127.0.0.1:8080/",
      authToken: "secret-token",
      fetch: fetchMock,
    });

    expect(await store.getRoom({ tenantId: undefined, roomId: "r1" })).toBeUndefined();
    await store.createRoom({ tenantId: "t1", roomId: "r1" });
    const created = await store.getRoom({ tenantId: "t1", roomId: "r1" });
    expect(created).toEqual({
      controlSeq: 0,
      control: { sendFilter: { mode: "NONE" }, holderId: null },
      leaseExpiresAt: null,
      eventSeq: 0,
    });

    const commit = await store.commitControl({
      room: { tenantId: "t1", roomId: "r1" },
      expectedControlSeq: 0,
      expectedHolderId: null,
      expectedLeaseExpiresAt: null,
      nextControlSeq: 1,
      nextControl: { sendFilter: { mode: "ALL" }, holderId: "op-1" },
      nextLeaseExpiresAt: 5000,
      idempotency: { requestId: "req-1", expiresAt: 9000 },
      now: 1000,
    });
    expect(commit).toEqual({ ok: true });
    expect(
      await store.getControlResponse({
        room: { tenantId: "t1", roomId: "r1" },
        requestId: "req-1",
        now: 2000,
      }),
    ).toBe(1);

    const appended = await store.appendEvents({
      room: { tenantId: "t1", roomId: "r1" },
      expectedControlSeq: 1,
      targetId: "web-console",
      events: [{ eventId: "e1", payload: { ok: true } }],
    });
    expect(appended).toEqual({
      ok: true,
      accepted: [{ eventId: "e1", eventSeq: 1 }],
      latestEventSeq: 1,
      appended: true,
    });

    expect(await store.nextLeaseExpiry()).toBe(5000);
    expect(await store.listExpiredLeaseRooms(5000)).toEqual([{ tenantId: "t1", roomId: "r1" }]);

    const badStore = new HttpRelayStore({
      apiBaseUrl: "http://127.0.0.1:8080",
      authToken: "wrong-token",
      fetch: fetchMock,
    });
    await expect(badStore.nextLeaseExpiry()).rejects.toThrow("401");
  });
});

describe("AsyncRelayCore + createRelayHandler integration", () => {
  it("authenticates via /api/auth/me, auto-creates rooms, handles lease/events, and streams SSE", async () => {
    const backing = new InMemoryRelayStore();
    const fetchMock = createMemoryBridgeFetch(backing, "valid-tok");
    const store = new HttpRelayStore({
      apiBaseUrl: "http://127.0.0.1:8080",
      authToken: "valid-tok",
      fetch: fetchMock,
    });
    let nowMs = 1_000;
    const core = new AsyncRelayCore({ store, now: () => nowMs });
    const controller = createRelayHandler(createAutoCreateRelayTarget(core), {
      now: () => nowMs,
      authenticate: createPythonAuthenticator({
        apiBaseUrl: "http://127.0.0.1:8080",
        fetch: fetchMock,
      }),
    });

    // 未認証は 401 かつ Room を自動作成しない
    const unauthRes = createMockRes();
    controller.handler(
      createMockReq({
        method: "GET",
        url: "/rooms/prof-1/control?targetId=web-console",
        headers: { "x-schema-version": "1", "x-request-id": "req-unauth" },
      }),
      unauthRes,
    );
    await unauthRes.done;
    expect(unauthRes.statusCode).toBe(401);
    expect(backing.getRoom({ tenantId: undefined, roomId: "prof-1" })).toBeUndefined();

    // 認証済み初回 GET で Room 自動作成
    const ctrlRes = createMockRes();
    controller.handler(
      createMockReq({
        method: "GET",
        url: "/rooms/prof-1/control?targetId=web-console",
        headers: {
          authorization: "Bearer valid-tok",
          "x-schema-version": "1",
          "x-request-id": "req-1",
        },
      }),
      ctrlRes,
    );
    await ctrlRes.done;
    expect(ctrlRes.statusCode).toBe(200);
    expect(JSON.parse(ctrlRes.chunks.join(""))).toEqual({
      controlSeq: 0,
      control: { sendFilter: { mode: "NONE" }, holderId: null },
    });

    // SSE 接続 (?token=...) を開き、CONTROL_UPDATED 通知を受信する
    const sseRes = createMockRes();
    controller.handler(
      createMockReq({
        method: "GET",
        url: "/rooms/prof-1/notifications?targetId=web-console&schemaVersion=1&requestId=sse-1&token=valid-tok",
      }),
      sseRes,
    );
    await vi.waitFor(() => {
      expect(sseRes.chunks.join("")).toContain(": connected\n\n");
    });

    // lease ACQUIRE -> SSE に CONTROL_UPDATED が届く
    const leaseRes = createMockRes();
    controller.handler(
      createMockReq({
        method: "POST",
        url: "/rooms/prof-1/lease",
        headers: {
          authorization: "Bearer valid-tok",
          "x-schema-version": "1",
          "x-request-id": "req-lease",
        },
        body: { operatorId: "op-1", action: "ACQUIRE" },
      }),
      leaseRes,
    );
    await leaseRes.done;
    expect(leaseRes.statusCode).toBe(200);
    expect(JSON.parse(leaseRes.chunks.join(""))).toEqual({ holderId: "op-1", controlSeq: 1 });
    expect(sseRes.chunks.join("")).toContain('"type":"CONTROL_UPDATED"');
    expect(sseRes.chunks.join("")).toContain('"controlSeq":1');

    // events push
    const eventsRes = createMockRes();
    controller.handler(
      createMockReq({
        method: "POST",
        url: "/rooms/prof-1/events",
        headers: {
          authorization: "Bearer valid-tok",
          "x-schema-version": "1",
          "x-request-id": "req-events",
        },
        body: {
          targetId: "web-console",
          controlSeq: 1,
          events: [{ eventId: "ev-1", payload: { type: "SCAN" } }],
        },
      }),
      eventsRes,
    );
    await eventsRes.done;
    expect(eventsRes.statusCode).toBe(200);
    expect(JSON.parse(eventsRes.chunks.join(""))).toEqual({
      accepted: [{ eventId: "ev-1", eventSeq: 1 }],
    });
    expect(sseRes.chunks.join("")).toContain('"type":"EVENTS_APPENDED"');

    sseRes.emitClose();
    controller.close();
  });
});
