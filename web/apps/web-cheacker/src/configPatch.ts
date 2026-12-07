import type { ConfigSectionSchema } from "@ops-ui/kit";

/** 節 → 項目 → 値。エディタの下書きと API の `config` が同じ形で持つ。 */
export type ConfigValues = Record<string, Record<string, unknown>>;

/** 節ごとの出どころと版番号。GET の `sections` の 1 要素。 */
export interface ConfigSectionState {
  source: "profile" | "common" | "default";
  /** プロファイルの行の版番号。行が無ければ null */
  revision: number | null;
}

/** PATCH で送る 1 つの節。`revision` は画面が最後に読んだ版番号。 */
export interface ConfigSectionPatch {
  revision: number | null;
  value: Record<string, unknown>;
}

function asRecord(raw: unknown): Record<string, unknown> {
  return typeof raw === "object" && raw !== null && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
}

/** スキーマが持つ項目だけを取り出し、無い項目は既定値で埋める。 */
export function pickSectionValues(section: ConfigSectionSchema, raw: unknown): Record<string, unknown> {
  const source = asRecord(raw);
  const picked: Record<string, unknown> = {};
  for (const field of section.fields) {
    const current = source[field.key];
    picked[field.key] = current === undefined ? field.defaultValue : current;
  }
  return picked;
}

/**
 * 下書きのうち、サーバーの値から変わった節だけを PATCH 用にまとめる。
 * 変わっていない節は送らない（他の端末が同じ節を直していても衝突させないため）。
 */
export function buildSectionPatches(
  schema: readonly ConfigSectionSchema[],
  serverConfig: Record<string, unknown>,
  sectionStates: Record<string, ConfigSectionState> | undefined,
  draft: ConfigValues,
): Record<string, ConfigSectionPatch> {
  const patches: Record<string, ConfigSectionPatch> = {};
  for (const section of schema) {
    const before = pickSectionValues(section, serverConfig[section.section]);
    const after = pickSectionValues(section, draft[section.section]);
    const changed = section.fields.some((field) => !Object.is(before[field.key], after[field.key]));
    if (changed) {
      patches[section.section] = {
        revision: sectionStates?.[section.section]?.revision ?? null,
        value: after,
      };
    }
  }
  return patches;
}
