import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { type ConfigSectionSchema, SchemaConfigEditor } from "../src/components/SchemaConfigEditor.js";

const SAMPLE_SCHEMA: readonly ConfigSectionSchema[] = [
  {
    section: "scan",
    title: "スキャン設定",
    fields: [
      { key: "workers", label: "同時実行数", type: "number", defaultValue: 2, min: 1, max: 10 },
      { key: "enabled", label: "有効化", type: "boolean", defaultValue: true },
      {
        key: "mode",
        label: "モード",
        type: "select",
        defaultValue: "fast",
        options: [
          { value: "fast", label: "Fast" },
          { value: "full", label: "Full" },
        ],
      },
    ],
  },
];

describe("SchemaConfigEditor", () => {
  it("任意スキーマから設定フォームを描画し、編集内容を保存コールバックへ渡す", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <SchemaConfigEditor
        schema={SAMPLE_SCHEMA}
        value={{ scan: { workers: 3, enabled: false, mode: "fast" } }}
        sourceLabel="profile"
        onSave={onSave}
      />,
    );

    expect(screen.getByLabelText("同時実行数")).toHaveValue(3);
    expect(screen.getByLabelText("有効化")).not.toBeChecked();

    fireEvent.change(screen.getByLabelText("同時実行数"), { target: { value: "5" } });
    fireEvent.click(screen.getByLabelText("有効化"));
    fireEvent.change(screen.getByLabelText("モード"), { target: { value: "full" } });
    expect(screen.getByText("未保存の変更あり")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "設定を保存" }));

    await waitFor(() => {
      expect(onSave).toHaveBeenCalledWith({
        scan: { workers: 5, enabled: true, mode: "full" },
      });
    });
    expect(screen.getByText("設定を保存しました")).toBeInTheDocument();
  });
});
