import { useEffect, useState } from "react";
import { ApiError } from "../client/apiClient.js";
import { formatDateTime } from "../format/formatDateTime.js";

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
  /** 渡すと、実行中のジョブに取り消しのボタンを出す。成功したら一覧を読み直す。 */
  onCancel?: (jobId: string) => Promise<void>;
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
    case "cancelled":
      // 利用者の操作による終了。障害（failed）と区別するため、警告色にも危険色にもしない
      return "ops-badge ops-badge-info";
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
  onCancel,
  pollIntervalMs = 2000,
}: JobRunnerPanelProps) {
  const [submitting, setSubmitting] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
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
      // 409 は「実行中」以外の理由でも返る（取り込み元ファイルが読めない場合など）。実行中のときだけ固定文にし、
      // それ以外はサーバーの説明をそのまま見せる。
      if (err instanceof ApiError && err.status === 409 && err.code === "scan_already_running") {
        setMessage({ kind: "error", text: "既に同じプロファイルで実行中のジョブがあります（二重実行防止）" });
      } else {
        setMessage({ kind: "error", text: err instanceof Error ? err.message : "ジョブ開始に失敗しました" });
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancel = async (jobId: string) => {
    if (!onCancel) return;
    setCancellingId(jobId);
    setMessage(null);
    try {
      await onCancel(jobId);
      setMessage({
        kind: "ok",
        text: "取り消しました。スキャンのプロセスは、最大30秒後に気づいて終了します（結果は保存されません）",
      });
    } catch (err) {
      if (err instanceof ApiError && (err.code === "job_not_cancellable" || err.code === "job_not_found")) {
        // 操作の間に、ジョブが終わった（または消えた）。最新の状態を見せるために、読み直す
        setMessage({ kind: "error", text: "このジョブはすでに終了しているため、取り消せませんでした" });
      } else {
        setMessage({ kind: "error", text: err instanceof Error ? err.message : "取り消しに失敗しました" });
      }
    } finally {
      setCancellingId(null);
    }
    await onRefresh();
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
        <div className="ops-job-grid">
          {jobs.map((job) => (
            <article key={job.id} className="ops-card ops-job-card">
              <div className="ops-job-card-head">
                <span className={statusBadgeClass(job.status)}>{job.status}</span>
                <div className="ops-job-card-meta">
                  <code>{job.id.slice(0, 8)}</code>
                  <span className="ops-cg-chip">{job.trigger_source}</span>
                </div>
              </div>
              <dl className="ops-cg-detail-list">
                <dt>開始</dt>
                <dd>{formatDateTime(job.started_at, { withSeconds: true })}</dd>
                <dt>終了</dt>
                <dd>{formatDateTime(job.finished_at, { withSeconds: true })}</dd>
              </dl>
              <div className="ops-job-card-result">
                {job.status === "cancelled" ? (
                  <span style={{ color: "var(--ops-muted)" }}>取り消されました</span>
                ) : job.error_message ? (
                  <span style={{ color: "var(--ops-danger)" }}>{job.error_message}</span>
                ) : (
                  <span style={{ color: "var(--ops-muted)" }}>
                    {job.exit_code !== null ? `exit=${job.exit_code}` : "処理中 / 結果待ち"}
                    {Object.keys(job.summary).length > 0 && ` (${JSON.stringify(job.summary)})`}
                  </span>
                )}
              </div>
              {onCancel && (job.status === "running" || job.status === "queued") && (
                <div>
                  <button
                    type="button"
                    className="ops-btn ops-btn-danger"
                    onClick={() => void handleCancel(job.id)}
                    disabled={cancellingId !== null}
                  >
                    {cancellingId === job.id ? "取り消し中..." : "取り消し"}
                  </button>
                </div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
