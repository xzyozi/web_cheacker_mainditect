import { useMemo, useState } from "react";

export interface LogFileMeta {
  name: string;
  size: number;
  modified_at: string;
}

export interface LogTailViewerProps {
  logs: readonly LogFileMeta[];
  selectedLog: string;
  lines: readonly string[];
  totalLines: number;
  tailCount: number;
  loading?: boolean;
  onSelectLog: (name: string) => void;
  onChangeTailCount: (tail: number) => void;
  onRefresh: () => Promise<void>;
}

function classifyLogLine(line: string): string {
  if (line.includes("ERROR") || line.includes("CRITICAL")) return "ops-log-line-err";
  if (line.includes("WARNING")) return "ops-log-line-warn";
  return "";
}

export function LogTailViewer({
  logs,
  selectedLog,
  lines,
  totalLines,
  tailCount,
  loading = false,
  onSelectLog,
  onChangeTailCount,
  onRefresh,
}: LogTailViewerProps) {
  const [filterText, setFilterText] = useState("");

  const visibleLines = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    if (!q) return lines;
    return lines.filter((line) => line.toLowerCase().includes(q));
  }, [lines, filterText]);

  return (
    <div>
      <div className="ops-card" style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
        <select
          className="ops-select"
          style={{ maxWidth: 280 }}
          value={selectedLog}
          onChange={(e) => onSelectLog(e.target.value)}
          aria-label="ログファイル選択"
        >
          {logs.length === 0 ? (
            <option value="">ログファイルなし</option>
          ) : (
            logs.map((file) => (
              <option key={file.name} value={file.name}>
                {file.name} ({Math.max(1, Math.round(file.size / 1024))} KB)
              </option>
            ))
          )}
        </select>

        <select
          className="ops-select"
          style={{ maxWidth: 130 }}
          value={String(tailCount)}
          onChange={(e) => onChangeTailCount(Number(e.target.value))}
          aria-label="表示行数"
        >
          <option value="100">末尾 100 行</option>
          <option value="200">末尾 200 行</option>
          <option value="500">末尾 500 行</option>
          <option value="1000">末尾 1000 行</option>
        </select>

        <input
          type="search"
          className="ops-input"
          style={{ flex: 1, minWidth: 180 }}
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
          placeholder="ログ行を絞り込み..."
          aria-label="ログ検索"
        />

        <button type="button" className="ops-btn" onClick={() => void onRefresh()} disabled={loading}>
          {loading ? "読込中..." : "再読込"}
        </button>
      </div>

      <div className="ops-card">
        <div style={{ fontSize: 12, color: "var(--ops-muted)", marginBottom: 8 }}>
          表示: {visibleLines.length} 行（全 {totalLines} 行中）
        </div>
        <div className="ops-log-box">
          {visibleLines.length === 0 ? (
            <span style={{ color: "#94a3b8" }}>表示できるログ行がありません</span>
          ) : (
            visibleLines.map((line, index) => (
              <div key={`${index}-${line.slice(0, 24)}`} className={classifyLogLine(line)}>
                {line}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
