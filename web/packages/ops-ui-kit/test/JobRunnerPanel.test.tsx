import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/client/apiClient.js";
import { JobRunnerPanel, type OpsJob } from "../src/components/JobRunnerPanel.js";

function renderPanel(onTrigger: () => Promise<OpsJob>) {
  render(<JobRunnerPanel jobs={[]} onTrigger={onTrigger} onRefresh={vi.fn().mockResolvedValue(undefined)} />);
  fireEvent.click(screen.getByRole("button", { name: "今すぐ実行" }));
}

describe("JobRunnerPanel の開始エラー表示", () => {
  it("scan_already_running の 409 は、二重実行防止の固定文を表示する", async () => {
    const onTrigger = vi
      .fn<() => Promise<OpsJob>>()
      .mockRejectedValue(new ApiError(409, "scan_already_running", "Request failed (409)"));
    renderPanel(onTrigger);

    expect(await screen.findByText("既に同じプロファイルで実行中のジョブがあります（二重実行防止）")).toBeInTheDocument();
  });

  it("実行中以外の 409（取り込み元ファイルが読めない）は、サーバーの説明をそのまま表示する", async () => {
    const message = "取り込み元の cheacker_url.json を読めません（invalid JSON）。直すか、不要なら削除してください。";
    const onTrigger = vi.fn<() => Promise<OpsJob>>().mockRejectedValue(new ApiError(409, "url_file_unreadable", message));
    renderPanel(onTrigger);

    expect(await screen.findByText(message)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText(/二重実行防止/)).not.toBeInTheDocument();
    });
  });

  it("409 以外のエラーは、これまでどおりエラーのメッセージを表示する", async () => {
    const onTrigger = vi.fn<() => Promise<OpsJob>>().mockRejectedValue(new ApiError(500, "scan_start_failed", "Request failed (500)"));
    renderPanel(onTrigger);

    expect(await screen.findByText("Request failed (500)")).toBeInTheDocument();
  });
});
