import { describe, expect, it } from "vitest";
import centralSchema from "../../../../config/config_schema.json";
import { buildSectionPatches, pickSectionValues, type ConfigSectionState } from "../src/configPatch.js";
import { WEB_CHEACKER_CONFIG_SCHEMA } from "../src/schema/configSchema.js";

const SCAN = WEB_CHEACKER_CONFIG_SCHEMA.find((section) => section.section === "scan")!;

const STATES: Record<string, ConfigSectionState> = {
  scan: { source: "profile", revision: 3 },
  notification: { source: "common", revision: null },
  screenshot: { source: "default", revision: null },
};

function draftFrom(config: Record<string, Record<string, unknown>>) {
  const draft: Record<string, Record<string, unknown>> = {};
  for (const section of WEB_CHEACKER_CONFIG_SCHEMA) {
    draft[section.section] = pickSectionValues(section, config[section.section]);
  }
  return draft;
}

describe("pickSectionValues", () => {
  it("スキーマの項目だけを取り出し、無い項目は既定値で埋める", () => {
    expect(pickSectionValues(SCAN, { worker_threads: 4, temporary_dir: "tmp" })).toEqual({
      worker_threads: 4,
      timeout_per_url: 60,
    });
  });

  it("節が無い・オブジェクトでない場合は既定値だけになる", () => {
    expect(pickSectionValues(SCAN, undefined)).toEqual({ worker_threads: 2, timeout_per_url: 60 });
    expect(pickSectionValues(SCAN, [1, 2])).toEqual({ worker_threads: 2, timeout_per_url: 60 });
    expect(pickSectionValues(SCAN, null)).toEqual({ worker_threads: 2, timeout_per_url: 60 });
  });
});

describe("buildSectionPatches", () => {
  const server = { scan: { worker_threads: 2, timeout_per_url: 60 }, notification: { type: "none" } };

  it("変更がなければ何も送らない（既定値で補った項目も差と見なさない）", () => {
    expect(buildSectionPatches(WEB_CHEACKER_CONFIG_SCHEMA, server, STATES, draftFrom(server))).toEqual({});
  });

  it("変えた節だけを、その節の版番号つきで返す", () => {
    const draft = draftFrom(server);
    draft.scan = { ...draft.scan, worker_threads: 4 };
    expect(buildSectionPatches(WEB_CHEACKER_CONFIG_SCHEMA, server, STATES, draft)).toEqual({
      scan: { revision: 3, value: { worker_threads: 4, timeout_per_url: 60 } },
    });
  });

  it("プロファイルの行が無い節は revision を null にする", () => {
    const draft = draftFrom(server);
    draft.notification = { ...draft.notification, type: "email" };
    expect(buildSectionPatches(WEB_CHEACKER_CONFIG_SCHEMA, server, STATES, draft)).toEqual({
      notification: { revision: null, value: { type: "email", notify_on_error: false } },
    });
  });

  it("sections が無い応答でも revision は null で送る", () => {
    const draft = draftFrom(server);
    draft.scan = { ...draft.scan, timeout_per_url: 90 };
    expect(buildSectionPatches(WEB_CHEACKER_CONFIG_SCHEMA, server, undefined, draft)).toEqual({
      scan: { revision: null, value: { worker_threads: 2, timeout_per_url: 90 } },
    });
  });

  it("複数の節を変えたらそれぞれ別の版番号で返し、送る値はスキーマの項目だけにする", () => {
    const draft = draftFrom(server);
    draft.scan = { ...draft.scan, worker_threads: 8, temporary_dir: "ignored" };
    draft.screenshot = { ...draft.screenshot, enabled: true };
    const patches = buildSectionPatches(WEB_CHEACKER_CONFIG_SCHEMA, server, STATES, draft);
    expect(Object.keys(patches).sort()).toEqual(["scan", "screenshot"]);
    expect(patches.scan).toEqual({ revision: 3, value: { worker_threads: 8, timeout_per_url: 60 } });
    expect(patches.screenshot).toEqual({
      revision: null,
      value: { enabled: true, email_width: 500, permanent_width: 1920 },
    });
  });
});

describe("WEB_CHEACKER_CONFIG_SCHEMA", () => {
  it("screenshot.enabled の既定値は設計（DS）と同じ false", () => {
    const screenshot = WEB_CHEACKER_CONFIG_SCHEMA.find((section) => section.section === "screenshot");
    const enabled = screenshot?.fields.find((field) => field.key === "enabled");
    expect(enabled?.defaultValue).toBe(false);
  });

  it("画面の既定値が一元定義ファイル config/config_schema.json と一致する", () => {
    // Python 側の一元定義と画面の既定値がずれないことを確かめる
    const central = centralSchema as unknown as {
      sections: Record<string, Record<string, { default: unknown }>>;
    };
    for (const section of WEB_CHEACKER_CONFIG_SCHEMA) {
      const items = central.sections[section.section];
      expect(items, `${section.section} が config_schema.json に無い`).toBeDefined();
      for (const field of section.fields) {
        expect(items?.[field.key]?.default, `${section.section}.${field.key}`).toBe(field.defaultValue);
      }
    }
  });
});
