export interface FormatDateTimeOptions {
  /** true のとき秒まで出す（ジョブの開始・終了など）。既定は分まで */
  withSeconds?: boolean;
}

const pad2 = (n: number): string => String(n).padStart(2, "0");

/**
 * 日時文字列を、閲覧者のローカル時刻の「YYYY-MM-DD HH:mm」へ整える。
 * 例: "2026-12-03T08:43:12.345678Z"（UTC）→ 日本時間では "2026-12-03 17:43"
 * - 空や null は "-"。
 * - 解釈できない値は、情報を隠さないよう元の文字列をそのまま返す。
 * - タイムゾーンを持たない文字列（"2026-12-03 10:05:09" など）は、ローカル時刻として読む。
 */
export function formatDateTime(value: string | null | undefined, options: FormatDateTimeOptions = {}): string {
  if (!value) return "-";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  const date = `${parsed.getFullYear()}-${pad2(parsed.getMonth() + 1)}-${pad2(parsed.getDate())}`;
  const time = `${pad2(parsed.getHours())}:${pad2(parsed.getMinutes())}`;
  return options.withSeconds ? `${date} ${time}:${pad2(parsed.getSeconds())}` : `${date} ${time}`;
}
