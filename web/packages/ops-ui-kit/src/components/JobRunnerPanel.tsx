import { useEffect, useState } from "react";
import { ApiError } from "../client/apiClient.js";

export interface OpsJob {
  id: string;
  status: string;
  trigger_source: string;
  started_at: string;
  finished_at: string;
  exit_code: number | null;
  error_message: string;
  summary: Record<string, unknown>;
}

export interface JobRunnerPanelProps {
  title?: string;
  triggerLabel?: string;
  jobs: readonly OpsJob[];
  loading?: boolean;
  onTrigger: () => Promise<OpsJob>;
  onRefresh: () => Promise<void>;
  pollIntervalMs?: number;
}

function statusBadgeClass(status: string): string {
  switch (status) {
    case "succeeded":
      return "ops-badge ops-badge-ok";
    case "failed":
      return "ops-badge ops-badge-danger";
    case "running":
    case "queued":
      return "ops-badge ops-badge-warn";
    default:
      return "ops-badge ops-badge-info";
  }
}

export function JobRunnerPanel({
  title = "ジョブ実行・履歴",
  triggerLabel = "今すぐ実行",
  jobs,
  loading = false,
  onTrigger,
  onRefresh,
  pollIntervalMs = 2000,
}: JobRunnerPanelProps) {
  const [submitting, setSubmitting] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const hasActiveJob = jobs.some((job) => job.status === "running" || job.status === "queued");

  useEffect(() => {
    if (!hasActiveJob) return;
    const timer = window.setInterval(() => {
      void onRefresh();
    }, pollIntervalMs);
    return () => window.clearInterval(timer);
  }, [hasActiveJob, onRefresh, pollIntervalMs]);

  const handleRun = async () => {
    setSubmitting(true);
    setMessage(null);
    try {
      const started = await onTrigger();
      setMessage({ kind: "ok", text: `ジョブを開始しました（ID: ${started.id.slice(0, 8)}）` });
      await onRefresh();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setMessage({ kind: "error", text: "既に同じプロファイルで実行中のジョブがあります（二重実行防止）" });
      } else {
        setMessage({ kind: "error", text: err instanceof Error ? err.message : "ジョブ開始に失敗しました" });
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <div className="ops-card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <div>
          <strong style={{ fontSize: 15 }}>{title}</strong>
          <div style={{ fontSize: 12.5, color: "var(--ops-muted)" }}>
            {hasActiveJob ? "バックグラウンドで実行中です（自動更新中）" : "待機中"}
          </div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button type="button" className="ops-btn" onClick={() => void onRefresh()} disabled={loading}>
            再読込
          </button>
          <button
            type="button"
            className="ops-btn ops-btn-primary"
            onClick={() => void handleRun()}
            disabled={submitting || hasActiveJob}
          >
            {hasActiveJob ? "実行中..." : submitting ? "開始中..." : triggerLabel}
          </button>
        </div>
      </div>

      {message && (
        <div className={`ops-alert ${message.kind === "ok" ? "ops-alert-ok" : "ops-alert-error"}`}>
          {message.text}
        </div>
      )}

      {jobs.length === 0 ? (
        <div className="ops-card" style={{ textAlign: "center", color: "var(--ops-muted)" }}>
          実行履歴はまだありません
        </div>
      ) : (
        <div className="ops-table-wrap">
          <table className="ops-table">
            <thead>
              <tr>
                <th>状態</th>
                <th>ジョブID</th>
                <th>起動元</th>
                <th>開始時刻</th>
                <th>終了時刻</th>
                <th>結果 / 詳細</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((job) => (
                <tr key={job.id}>
                  <td>
                    <span className={statusBadgeClass(job.status)}>{job.status}</span>
                  </td>
                  <td>
                    <code>{job.id.slice(0, 8)}</code>
                  </td>
                  <td>{job.trigger_source}</td>
                  <td>{job.started_at}</td>
                  <td>{job.finished_at || "-"}</td>
                  <td>
                    {job.error_message ? (
                      <span style={{ color: "var(--ops-danger)" }}>{job.error_message}</span>
                    ) : (
                      <span>
                        {job.exit_code !== null ? `exit=${job.exit_code}` : "-"}
                        {Object.keys(job.summary).length > 0 && ` (${JSON.stringify(job.summary)})`}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
