import { type FormEvent, useEffect, useState } from "react";

export type ConfigFieldType = "boolean" | "number" | "string" | "select";

export interface ConfigFieldSchema {
  key: string;
  label: string;
  type: ConfigFieldType;
  description?: string;
  defaultValue: boolean | number | string;
  min?: number;
  max?: number;
  step?: number;
  options?: readonly { value: string; label: string }[];
}

export interface ConfigSectionSchema {
  section: string;
  title: string;
  description?: string;
  fields: readonly ConfigFieldSchema[];
}

export interface SchemaConfigEditorProps {
  schema: readonly ConfigSectionSchema[];
  value: Record<string, unknown>;
  sourceLabel?: string;
  saving?: boolean;
  onSave: (nextConfig: Record<string, Record<string, unknown>>) => Promise<void>;
}

function normalizeDraft(
  schema: readonly ConfigSectionSchema[],
  value: Record<string, unknown>,
): Record<string, Record<string, unknown>> {
  const next: Record<string, Record<string, unknown>> = {};
  for (const sec of schema) {
    const rawSec = value[sec.section];
    const secRecord =
      typeof rawSec === "object" && rawSec !== null && !Array.isArray(rawSec)
        ? { ...(rawSec as Record<string, unknown>) }
        : {};
    for (const field of sec.fields) {
      if (secRecord[field.key] === undefined) {
        secRecord[field.key] = field.defaultValue;
      }
    }
    next[sec.section] = secRecord;
  }
  return next;
}

export function SchemaConfigEditor({
  schema,
  value,
  sourceLabel,
  saving = false,
  onSave,
}: SchemaConfigEditorProps) {
  const [draft, setDraft] = useState<Record<string, Record<string, unknown>>>(() => normalizeDraft(schema, value));
  const [dirty, setDirty] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => {
    setDraft(normalizeDraft(schema, value));
    setDirty(false);
  }, [schema, value]);

  const updateField = (section: string, key: string, nextVal: unknown) => {
    setDraft((prev) => ({
      ...prev,
      [section]: {
        ...(prev[section] ?? {}),
        [key]: nextVal,
      },
    }));
    setDirty(true);
    setFeedback(null);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setFeedback(null);
    try {
      await onSave(draft);
      setDirty(false);
      setFeedback({ kind: "ok", text: "設定を保存しました" });
    } catch (err) {
      setFeedback({ kind: "error", text: err instanceof Error ? err.message : "保存に失敗しました" });
    }
  };

  return (
    <form onSubmit={handleSubmit}>
      <div className="ops-card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <div>
          <strong>設定エディタ</strong>
          {sourceLabel && (
            <span className="ops-badge ops-badge-info" style={{ marginLeft: 10 }}>
              参照元: {sourceLabel}
            </span>
          )}
          {dirty && (
            <span className="ops-badge ops-badge-warn" style={{ marginLeft: 8 }}>
              未保存の変更あり
            </span>
          )}
        </div>
        <button type="submit" className="ops-btn ops-btn-primary" disabled={saving}>
          {saving ? "保存中..." : "設定を保存"}
        </button>
      </div>

      {feedback && (
        <div className={`ops-alert ${feedback.kind === "ok" ? "ops-alert-ok" : "ops-alert-error"}`}>
          {feedback.text}
        </div>
      )}

      <div className="ops-config-grid">
        {schema.map((sec) => {
          const secValues = draft[sec.section] ?? {};
          return (
            <div key={sec.section} className="ops-card">
            <h3 style={{ margin: "0 0 4px", fontSize: 16 }}>{sec.title}</h3>
            {sec.description && (
              <p style={{ margin: "0 0 14px", fontSize: 13, color: "var(--ops-muted)" }}>{sec.description}</p>
            )}
            <div className="ops-form-grid">
              {sec.fields.map((field) => {
                const inputId = `cfg-${sec.section}-${field.key}`;
                const curVal = secValues[field.key] ?? field.defaultValue;
                return (
                  <div key={field.key} className="ops-field">
                    <label htmlFor={inputId}>{field.label}</label>
                    {field.type === "boolean" && (
                      <div>
                        <input
                          id={inputId}
                          type="checkbox"
                          checked={Boolean(curVal)}
                          onChange={(e) => updateField(sec.section, field.key, e.target.checked)}
                        />{" "}
                        <span style={{ fontSize: 13 }}>{Boolean(curVal) ? "有効" : "無効"}</span>
                      </div>
                    )}
                    {field.type === "number" && (
                      <input
                        id={inputId}
                        type="number"
                        className="ops-input"
                        min={field.min}
                        max={field.max}
                        step={field.step ?? 1}
                        value={typeof curVal === "number" ? curVal : Number(field.defaultValue)}
                        onChange={(e) => updateField(sec.section, field.key, Number(e.target.value))}
                      />
                    )}
                    {field.type === "string" && (
                      <input
                        id={inputId}
                        type="text"
                        className="ops-input"
                        value={typeof curVal === "string" ? curVal : String(field.defaultValue)}
                        onChange={(e) => updateField(sec.section, field.key, e.target.value)}
                      />
                    )}
                    {field.type === "select" && (
                      <select
                        id={inputId}
                        className="ops-select"
                        value={typeof curVal === "string" ? curVal : String(field.defaultValue)}
                        onChange={(e) => updateField(sec.section, field.key, e.target.value)}
                      >
                        {(field.options ?? []).map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    )}
                    {field.description && <div className="ops-field-help">{field.description}</div>}
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}
      </div>
    </form>
  );
}
