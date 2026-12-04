import type { WatchedUrlRecord } from "./api/webCheackerApi.js";

/**
 * 「更新あり」と表示する期間（日）。
 * 暫定値。決める人と条件は docs/analysis/UI比較_既存HTMLとWeb管理画面.md の Q-3 を参照。
 */
export const RECENT_UPDATE_DAYS = 7;

const DAY_MS = 24 * 60 * 60 * 1000;

export type ScanStatusKey = "updated" | "unchanged" | "unchecked";

export interface ScanStatus {
  key: ScanStatusKey;
  label: string;
  tone: "info" | "warn" | "muted";
}

/** 日時文字列をミリ秒へ変換する。空文字と解釈できない値は null */
export function parseTimestamp(value: string): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed;
}

/**
 * 監視URLの更新状態を、保存済みの値から決める。
 * - 未チェック: スキャン結果（result_vl）も更新日時も空。まだ一度もスキャンされていない。
 * - 更新あり: 更新日時（リンクのハッシュが変わった時刻）が、直近 RECENT_UPDATE_DAYS 日以内。
 *   初回スキャンも「ハッシュが空から変わった」扱いで更新日時が入るため、登録直後の URL も一定期間は「更新あり」になる。
 * - 変化なし: 上記以外。更新日時が解釈できない値のときも、更新とは断定せずここに入れる。
 */
export function deriveScanStatus(
  row: Pick<WatchedUrlRecord, "result_vl" | "updated_datetime">,
  now: Date,
): ScanStatus {
  if (!row.result_vl && !row.updated_datetime) {
    return { key: "unchecked", label: "未チェック", tone: "warn" };
  }
  const updatedAt = parseTimestamp(row.updated_datetime);
  if (updatedAt !== null && now.getTime() - updatedAt <= RECENT_UPDATE_DAYS * DAY_MS) {
    return { key: "updated", label: "更新あり", tone: "info" };
  }
  return { key: "unchanged", label: "変化なし", tone: "muted" };
}

/** 日時文字列を新しい順に並べる比較関数。空や解釈できない値は末尾へ送る */
export function compareTimestampDesc(a: string, b: string): number {
  const ta = parseTimestamp(a);
  const tb = parseTimestamp(b);
  if (ta === null && tb === null) return 0;
  if (ta === null) return 1;
  if (tb === null) return -1;
  return tb - ta;
}
