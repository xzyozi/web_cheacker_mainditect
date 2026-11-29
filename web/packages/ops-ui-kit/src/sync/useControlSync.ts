import { useEffect, useState } from "react";
import {
  ControlStore,
  DomainStore,
  type Reducer,
  type StoredEvent,
  SyncEngine,
  type SyncState,
} from "@csu/core";
import { IndexedDbStoragePort } from "@csu/storage-indexeddb";
import { HttpTransport } from "@csu/transport-http";

export interface UseControlSyncOptions<TState> {
  relayUrl?: string;
  roomId: string;
  targetId: string;
  dbName?: string;
  initialState: TState;
  reducer: Reducer<TState>;
  getToken: () => string | null;
}

export interface ControlSyncHandle<TState> {
  enabled: boolean;
  syncState: SyncState | "disabled";
  state: TState;
  error: string | null;
}

export function useControlSync<TState>({
  relayUrl,
  roomId,
  targetId,
  dbName = "ops-ui-sync",
  initialState,
  reducer,
  getToken,
}: UseControlSyncOptions<TState>): ControlSyncHandle<TState> {
  const [syncState, setSyncState] = useState<SyncState | "disabled">(relayUrl ? "Stopped" : "disabled");
  const [state, setState] = useState<TState>(initialState);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!relayUrl) {
      setSyncState("disabled");
      return;
    }

    let cancelled = false;
    let engine: SyncEngine | null = null;
    let storage: IndexedDbStoragePort | null = null;

    const start = async () => {
      try {
        storage = await IndexedDbStoragePort.open({ dbName });
        if (cancelled) {
          storage.close();
          return;
        }
        const domainStore = new DomainStore<TState>(storage, roomId, reducer, initialState);
        await domainStore.restore();
        if (!cancelled) setState(domainStore.state);

        const controlStore = new ControlStore();
        const transport = new HttpTransport({
          baseUrl: relayUrl,
          schemaVersion: "1",
          authToken: () => getToken() ?? undefined,
        });

        let seq = 0;
        engine = new SyncEngine({
          roomId,
          targetId,
          storage,
          controlStore,
          transport,
          scheduler: {
            setTimeout: (cb, ms) => {
              const id = window.setTimeout(cb, ms);
              return () => window.clearTimeout(id);
            },
            setInterval: (cb, ms) => {
              const id = window.setInterval(cb, ms);
              return () => window.clearInterval(id);
            },
          },
          newRequestId: () => `req-${++seq}-${crypto.randomUUID()}`,
          onStateChange: (next) => {
            if (!cancelled) setSyncState(next);
          },
        });
        engine.connect();
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Sync initialization failed");
      }
    };

    void start();

    return () => {
      cancelled = true;
      engine?.disconnect();
      storage?.close();
    };
  }, [relayUrl, roomId, targetId, dbName, reducer, initialState, getToken]);

  return {
    enabled: Boolean(relayUrl),
    syncState,
    state,
    error,
  };
}

export type { Reducer, StoredEvent, SyncState };
