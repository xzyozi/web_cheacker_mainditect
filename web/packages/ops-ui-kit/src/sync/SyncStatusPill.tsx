import type { SyncState } from "./useControlSync.js";

export interface SyncStatusPillProps {
  state: SyncState | "disabled";
  error?: string | null;
}

export function SyncStatusPill({ state, error }: SyncStatusPillProps) {
  if (state === "disabled") {
    return (
      <span className="ops-badge ops-badge-info" title="control-sync-ui リレー未指定（ローカルAPI単体動作）">
        Sync: API直結
      </span>
    );
  }
  if (error) {
    return (
      <span className="ops-badge ops-badge-danger" title={error}>
        Sync: エラー
      </span>
    );
  }
  const badgeClass =
    state === "Ready" ? "ops-badge ops-badge-ok" : state === "Stopped" ? "ops-badge ops-badge-danger" : "ops-badge ops-badge-warn";
  return <span className={badgeClass}>Sync: {state}</span>;
}
