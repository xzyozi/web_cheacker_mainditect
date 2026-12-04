import { describe, expect, it } from "vitest";
import { RECENT_UPDATE_DAYS, compareTimestampDesc, deriveScanStatus, parseTimestamp } from "../src/urlListView.js";

const NOW = new Date("2026-12-04T00:00:00Z");

function daysAgo(days: number): string {
  return new Date(NOW.getTime() - days * 24 * 60 * 60 * 1000).toISOString();
}

describe("deriveScanStatus", () => {
  it("result_vl も updated_datetime も空なら未チェック", () => {
    const status = deriveScanStatus({ result_vl: "", updated_datetime: "" }, NOW);
    expect(status).toEqual({ key: "unchecked", label: "未チェック", tone: "warn" });
  });

  it("更新日時が直近 RECENT_UPDATE_DAYS 日以内なら更新あり（ちょうど境界の日時も含む）", () => {
    expect(deriveScanStatus({ result_vl: "h", updated_datetime: daysAgo(1) }, NOW).key).toBe("updated");
    expect(deriveScanStatus({ result_vl: "h", updated_datetime: daysAgo(RECENT_UPDATE_DAYS) }, NOW).key).toBe("updated");
    expect(deriveScanStatus({ result_vl: "h", updated_datetime: daysAgo(1) }, NOW).label).toBe("更新あり");
  });

  it("更新日時が期間より古ければ変化なし", () => {
    const status = deriveScanStatus({ result_vl: "h", updated_datetime: daysAgo(RECENT_UPDATE_DAYS + 1) }, NOW);
    expect(status).toEqual({ key: "unchanged", label: "変化なし", tone: "muted" });
  });

  it("更新日時が解釈できない値のときは、更新とは断定せず変化なしにする", () => {
    expect(deriveScanStatus({ result_vl: "h", updated_datetime: "not-a-date" }, NOW).key).toBe("unchanged");
  });

  it("result_vl が空でも更新日時があれば、スキャン済みとして扱う", () => {
    expect(deriveScanStatus({ result_vl: "", updated_datetime: daysAgo(30) }, NOW).key).toBe("unchanged");
  });
});

describe("parseTimestamp / compareTimestampDesc", () => {
  it("空文字と解釈できない値は null", () => {
    expect(parseTimestamp("")).toBeNull();
    expect(parseTimestamp("xx")).toBeNull();
    expect(parseTimestamp("2026-11-29T00:00:00Z")).toBe(Date.parse("2026-11-29T00:00:00Z"));
  });

  it("新しい日時を先に並べ、空や不正な値は末尾へ送る", () => {
    const values = ["", "2026-11-01T00:00:00Z", "bad", "2026-11-29T00:00:00Z"];
    expect([...values].sort(compareTimestampDesc)).toEqual(["2026-11-29T00:00:00Z", "2026-11-01T00:00:00Z", "", "bad"]);
  });
});
