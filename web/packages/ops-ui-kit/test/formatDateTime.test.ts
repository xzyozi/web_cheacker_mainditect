import { describe, expect, it } from "vitest";
import { formatDateTime } from "../src/format/formatDateTime.js";

const pad2 = (n: number): string => String(n).padStart(2, "0");

/** 実行環境のタイムゾーンに依存しないよう、期待値は同じ Date のローカル成分から組み立てる */
function expectedLocal(iso: string, withSeconds: boolean): string {
  const d = new Date(iso);
  const base = `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  return withSeconds ? `${base}:${pad2(d.getSeconds())}` : base;
}

describe("formatDateTime", () => {
  it("ISO 8601（UTC・小数秒つき）をローカル時刻の YYYY-MM-DD HH:mm にする", () => {
    const iso = "2026-12-03T08:43:12.345678Z";
    const result = formatDateTime(iso);
    expect(result).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
    expect(result).toBe(expectedLocal(iso, false));
  });

  it("withSeconds を指定すると秒まで出す", () => {
    const iso = "2026-12-03T08:43:12Z";
    expect(formatDateTime(iso, { withSeconds: true })).toBe(expectedLocal(iso, true));
    expect(formatDateTime(iso, { withSeconds: true })).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);
  });

  it("タイムゾーンを持たない文字列は、ローカル時刻として読む（変換でずれない）", () => {
    expect(formatDateTime("2026-12-03 10:05:09")).toBe("2026-12-03 10:05");
    expect(formatDateTime("2026-12-03T10:05:09", { withSeconds: true })).toBe("2026-12-03 10:05:09");
  });

  it("空・null・undefined は「-」にする", () => {
    expect(formatDateTime("")).toBe("-");
    expect(formatDateTime(null)).toBe("-");
    expect(formatDateTime(undefined)).toBe("-");
  });

  it("解釈できない値は、情報を隠さず元の文字列を返す", () => {
    expect(formatDateTime("not-a-date")).toBe("not-a-date");
  });
});
