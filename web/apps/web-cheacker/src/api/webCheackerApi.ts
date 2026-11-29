import type { LogFileMeta, OpsApiClient, OpsJob } from "@ops-ui/kit";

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

  async saveConfig(profile: string, config: Record<string, Record<string, unknown>>): Promise<ProfileConfigResponse> {
    return this.client.requestJson<ProfileConfigResponse>(`/api/profiles/${encodeURIComponent(profile)}/config`, {
      method: "PUT",
      body: JSON.stringify({ config }),
    });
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

  async listLogs(): Promise<LogFileMeta[]> {
    const res = await this.client.requestJson<{ logs: LogFileMeta[] }>("/api/logs");
    return res.logs;
  }

  async getLogTail(filename: string, tail: number): Promise<LogTailResponse> {
    return this.client.requestJson<LogTailResponse>(`/api/logs/${encodeURIComponent(filename)}?tail=${tail}`);
  }
}
