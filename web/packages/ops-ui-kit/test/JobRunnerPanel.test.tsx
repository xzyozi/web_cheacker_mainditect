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

describe("JobRunnerPanel の取り消し", () => {
  const baseJob: OpsJob = {
    id: "job-running-1",
    status: "running",
    trigger_source: "web",
    started_at: "2026-12-07T00:00:00Z",
    finished_at: "",
    exit_code: null,
    error_message: "",
    summary: {},
  };

  function renderWithCancel(jobs: OpsJob[], onCancel: (jobId: string) => Promise<void>) {
    const onRefresh = vi.fn().mockResolvedValue(undefined);
    render(<JobRunnerPanel jobs={jobs} onTrigger={vi.fn()} onRefresh={onRefresh} onCancel={onCancel} />);
    return { onRefresh };
  }

  it("onCancel を渡さないときは、取り消しのボタンを出さない", () => {
    render(<JobRunnerPanel jobs={[baseJob]} onTrigger={vi.fn()} onRefresh={vi.fn()} />);

    expect(screen.queryByRole("button", { name: "取り消し" })).not.toBeInTheDocument();
  });

  it("実行中のジョブにだけ取り消しのボタンを出し、押すとそのジョブ ID で onCancel を呼んで読み直す", async () => {
    const finished: OpsJob = { ...baseJob, id: "job-done-0001", status: "succeeded", exit_code: 0 };
    const onCancel = vi.fn<(jobId: string) => Promise<void>>().mockResolvedValue(undefined);
    const { onRefresh } = renderWithCancel([baseJob, finished], onCancel);

    // 終わったジョブには出ない（実行中の 1 件だけ）
    expect(screen.getAllByRole("button", { name: "取り消し" })).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "取り消し" }));

    await waitFor(() => {
      expect(onCancel).toHaveBeenCalledWith("job-running-1");
    });
    expect(await screen.findByText(/取り消しました/)).toBeInTheDocument();
    await waitFor(() => {
      expect(onRefresh).toHaveBeenCalled();
    });
  });

  it("操作の間にジョブが終わっていた（job_not_cancellable）ときは、その旨を表示して読み直す", async () => {
    const onCancel = vi
      .fn<(jobId: string) => Promise<void>>()
      .mockRejectedValue(new ApiError(409, "job_not_cancellable", "Request failed (409)"));
    const { onRefresh } = renderWithCancel([baseJob], onCancel);

    fireEvent.click(screen.getByRole("button", { name: "取り消し" }));

    expect(await screen.findByText("このジョブはすでに終了しているため、取り消せませんでした")).toBeInTheDocument();
    await waitFor(() => {
      expect(onRefresh).toHaveBeenCalled();
    });
  });

  it("取り消されたジョブは、失敗ではなく「取り消されました」と表示し、取り消しのボタンを出さない", () => {
    const cancelled: OpsJob = {
      ...baseJob,
      id: "job-cancel-01",
      status: "cancelled",
      finished_at: "2026-12-07T00:01:00Z",
      error_message: "Scan job cancelled via the API.",
    };
    renderWithCancel([cancelled], vi.fn());

    expect(screen.getByText("取り消されました")).toBeInTheDocument();
    // 内部向けの英語の理由は、利用者には見せない
    expect(screen.queryByText("Scan job cancelled via the API.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "取り消し" })).not.toBeInTheDocument();
    expect(screen.getByText("cancelled")).toHaveClass("ops-badge-info");
  });
});
