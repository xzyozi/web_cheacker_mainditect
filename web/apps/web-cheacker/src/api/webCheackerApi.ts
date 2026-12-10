import { ApiError, type LogFileMeta, type OpsApiClient, type OpsJob } from "@ops-ui/kit";
import type { ConfigSectionPatch, ConfigSectionState } from "../configPatch.js";

export interface WatchedUrlRecord {
  id: number;
  profile: string;
  url: string;
  run_code: string;
  result_vl: string;
  updated_datetime: string;
  full_scan_datetime: string;
  css_selector_list: string[];
  web_page_type: string;
  image_filename: string;
  created_at: string;
}

export interface ProfileConfigResponse {
  profile: string;
  source: "profile" | "common" | "default";
  config: Record<string, unknown>;
  /** 節ごとの出どころと版番号。保存（PATCH）で期待する版番号に使う */
  sections?: Record<string, ConfigSectionState>;
}

/** 保存しようとした節が、読み込んだ後に他の端末で変更されていた（HTTP 409）。 */
export class ConfigRevisionConflictError extends Error {
  /** 衝突した節の名前 */
  readonly sections: readonly string[];

  constructor(sections: readonly string[]) {
    super("他の端末で設定が変更されていました。最新の内容を読み込み直したので、確認して、もう一度保存してください。");
    this.name = "ConfigRevisionConflictError";
    this.sections = sections;
  }
}

function extractConflictSections(body: unknown): string[] {
  if (typeof body !== "object" || body === null) return [];
  const sections = (body as { sections?: unknown }).sections;
  if (typeof sections !== "object" || sections === null) return [];
  return Object.keys(sections);
}

export interface LogTailResponse {
  name: string;
  lines: string[];
  total_lines: number;
}

export class WebCheackerApi {
  readonly client: OpsApiClient;

  constructor(client: OpsApiClient) {
    this.client = client;
  }

  async listProfiles(): Promise<string[]> {
    const res = await this.client.requestJson<{ profiles: string[] }>("/api/profiles");
    return res.profiles;
  }

  async listUrls(profile: string): Promise<WatchedUrlRecord[]> {
    const res = await this.client.requestJson<{ urls: WatchedUrlRecord[] }>(
      `/api/profiles/${encodeURIComponent(profile)}/urls`,
    );
    return res.urls;
  }

  async addUrl(profile: string, url: string): Promise<WatchedUrlRecord> {
    const res = await this.client.requestJson<{ item: WatchedUrlRecord }>(
      `/api/profiles/${encodeURIComponent(profile)}/urls`,
      {
        method: "POST",
        body: JSON.stringify({ url }),
      },
    );
    return res.item;
  }

  async deleteUrl(profile: string, url: string): Promise<void> {
    const encodedProfile = encodeURIComponent(profile);
    await this.client.requestJson<{ deleted: boolean }>(
      `/api/profiles/${encodedProfile}/urls?url=${encodeURIComponent(url)}`,
      { method: "DELETE" },
    );
  }

  async getConfig(profile: string): Promise<ProfileConfigResponse> {
    return this.client.requestJson<ProfileConfigResponse>(`/api/profiles/${encodeURIComponent(profile)}/config`);
  }

  /**
   * 変えた節だけを版番号付きで保存する。版番号が 1 つでも古ければサーバーは何も保存せず 409 を返し、
   * ここでは {@link ConfigRevisionConflictError} に変えて投げる。
   */
  async patchConfig(profile: string, sections: Record<string, ConfigSectionPatch>): Promise<ProfileConfigResponse> {
    try {
      return await this.client.requestJson<ProfileConfigResponse>(
        `/api/profiles/${encodeURIComponent(profile)}/config`,
        {
          method: "PATCH",
          body: JSON.stringify({ sections }),
        },
      );
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "revision_conflict") {
        throw new ConfigRevisionConflictError(extractConflictSections(err.body));
      }
      throw err;
    }
  }

  imagePath(profile: string, filename: string): string {
    return `/api/profiles/${encodeURIComponent(profile)}/images/${encodeURIComponent(filename)}`;
  }

  async listScans(profile: string): Promise<OpsJob[]> {
    const res = await this.client.requestJson<{ jobs: OpsJob[] }>(
      `/api/profiles/${encodeURIComponent(profile)}/scans`,
    );
    return res.jobs;
  }

  async startScan(profile: string): Promise<OpsJob> {
    const res = await this.client.requestJson<{ job: OpsJob }>(
      `/api/profiles/${encodeURIComponent(profile)}/scans`,
      { method: "POST" },
    );
    return res.job;
  }

  /**
   * 実行中のスキャンを取り消す。ジョブはすぐ `cancelled` になるが、持ち主のスキャンのプロセスは、次の生存通知
   * （最大30秒後）で気づいて終わる。すでに終わっていれば 409 `job_not_cancellable`、無ければ 404 `job_not_found`。
   */
  async cancelScan(jobId: string): Promise<OpsJob> {
    const res = await this.client.requestJson<{ job: OpsJob }>(`/api/scans/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
    });
    return res.job;
  }

  async listLogs(): Promise<LogFileMeta[]> {
    const res = await this.client.requestJson<{ logs: LogFileMeta[] }>("/api/logs");
    return res.logs;
  }

  async getLogTail(filename: string, tail: number): Promise<LogTailResponse> {
    return this.client.requestJson<LogTailResponse>(`/api/logs/${encodeURIComponent(filename)}?tail=${tail}`);
  }
}
