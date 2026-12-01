import {
  AppShell,
  AuthGate,
  AuthImage,
  type DataColumn,
  DataListView,
  ImageLightboxModal,
  JobRunnerPanel,
  type LogFileMeta,
  LogTailViewer,
  type NavItem,
  OpsApiClient,
  type OpsJob,
  SchemaConfigEditor,
  SyncStatusPill,
  useControlSync,
} from "@ops-ui/kit";
import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { type ProfileConfigResponse, type WatchedUrlRecord, WebCheackerApi } from "./api/webCheackerApi.js";
import { WEB_CHEACKER_CONFIG_SCHEMA } from "./schema/configSchema.js";

const NAV_ITEMS: readonly NavItem[] = [
  { id: "urls", label: "監視URL一覧" },
  { id: "scans", label: "スキャン実行・履歴" },
  { id: "config", label: "設定 (config.yaml)" },
  { id: "logs", label: "ログ閲覧" },
];

interface SyncSnapshotState {
  readonly lastProfile: string;
}

const syncReducer = (state: SyncSnapshotState): SyncSnapshotState => state;

export interface WebCheackerConsoleProps {
  client: OpsApiClient;
  relayUrl?: string;
}

export function resolveApiBaseUrl(explicitBaseUrl?: string): string {
  if (explicitBaseUrl !== undefined && explicitBaseUrl !== "") {
    return explicitBaseUrl.replace(/\/+$/, "");
  }
  if (typeof document !== "undefined") {
    const metaContent = document.querySelector('meta[name="wcm-base-path"]')?.getAttribute("content");
    if (metaContent) {
      return metaContent.replace(/\/+$/, "");
    }
  }
  return "";
}

export function resolveRelayUrl(
  explicitRelayUrl: string | undefined,
  relayEnabled: boolean,
  client: OpsApiClient,
): string | undefined {
  if (explicitRelayUrl) {
    return explicitRelayUrl;
  }
  return relayEnabled ? client.buildUrl("/relay") : undefined;
}

interface AuthenticatedConsoleProps {
  client: OpsApiClient;
  relayUrl?: string;
  relayEnabled: boolean;
  authEnabled: boolean;
  logout: () => void;
}

function AuthenticatedConsole({
  client,
  relayUrl,
  relayEnabled,
  authEnabled,
  logout,
}: AuthenticatedConsoleProps) {
  const api = useMemo(() => new WebCheackerApi(client), [client]);
  const [activeNav, setActiveNav] = useState("urls");
  const [profiles, setProfiles] = useState<string[]>([]);
  const [selectedProfile, setSelectedProfile] = useState<string>("");
  const [urls, setUrls] = useState<WatchedUrlRecord[]>([]);
  const [newUrl, setNewUrl] = useState("");
  const [urlError, setUrlError] = useState<string | null>(null);
  const [addingUrl, setAddingUrl] = useState(false);

  const [configState, setConfigState] = useState<ProfileConfigResponse | null>(null);
  const [savingConfig, setSavingConfig] = useState(false);

  const [jobs, setJobs] = useState<OpsJob[]>([]);
  const [loadingJobs, setLoadingJobs] = useState(false);

  const [logs, setLogs] = useState<LogFileMeta[]>([]);
  const [selectedLog, setSelectedLog] = useState("");
  const [logLines, setLogLines] = useState<string[]>([]);
  const [logTotalLines, setLogTotalLines] = useState(0);
  const [tailCount, setTailCount] = useState(200);
  const [loadingLogs, setLoadingLogs] = useState(false);

  const [lightbox, setLightbox] = useState<{ src: string; caption: string } | null>(null);

  const getToken = useCallback(() => client.tokenStore.getToken(), [client]);
  const effectiveRelayUrl = resolveRelayUrl(relayUrl, relayEnabled, client);
  const initialSyncState = useMemo(() => ({ lastProfile: selectedProfile || "default" }), [selectedProfile]);
  const syncHandle = useControlSync({
    relayUrl: effectiveRelayUrl,
    roomId: selectedProfile ? `profile-${selectedProfile}` : "default",
    targetId: "web-console",
    initialState: initialSyncState,
    reducer: syncReducer,
    getToken,
  });

  const loadProfiles = useCallback(async () => {
    const list = await api.listProfiles();
    setProfiles(list);
    setSelectedProfile((prev) => (prev && list.includes(prev) ? prev : (list[0] ?? "")));
  }, [api]);

  const loadProfileData = useCallback(
    async (profile: string) => {
      if (!profile) return;
      const [nextUrls, nextCfg, nextJobs] = await Promise.all([
        api.listUrls(profile),
        api.getConfig(profile),
        api.listScans(profile),
      ]);
      setUrls(nextUrls);
      setConfigState(nextCfg);
      setJobs(nextJobs);
    },
    [api],
  );

  const loadLogs = useCallback(async () => {
    setLoadingLogs(true);
    try {
      const files = await api.listLogs();
      setLogs(files);
      const target = selectedLog && files.some((f) => f.name === selectedLog) ? selectedLog : (files[0]?.name ?? "");
      setSelectedLog(target);
      if (target) {
        const detail = await api.getLogTail(target, tailCount);
        setLogLines(detail.lines);
        setLogTotalLines(detail.total_lines);
      } else {
        setLogLines([]);
        setLogTotalLines(0);
      }
    } finally {
      setLoadingLogs(false);
    }
  }, [api, selectedLog, tailCount]);

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  useEffect(() => {
    if (selectedProfile) {
      void loadProfileData(selectedProfile);
    }
  }, [selectedProfile, loadProfileData]);

  useEffect(() => {
    if (activeNav === "logs") {
      void loadLogs();
    }
  }, [activeNav, loadLogs]);

  const handleAddUrl = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedProfile || !newUrl.trim()) return;
    setAddingUrl(true);
    setUrlError(null);
    try {
      await api.addUrl(selectedProfile, newUrl.trim());
      setNewUrl("");
      await loadProfileData(selectedProfile);
    } catch (err) {
      setUrlError(err instanceof Error ? err.message : "URL の追加に失敗しました");
    } finally {
      setAddingUrl(false);
    }
  };

  const handleDeleteUrl = async (targetUrl: string) => {
    if (!selectedProfile) return;
    setUrlError(null);
    try {
      await api.deleteUrl(selectedProfile, targetUrl);
      await loadProfileData(selectedProfile);
    } catch (err) {
      setUrlError(err instanceof Error ? err.message : "URL の削除に失敗しました");
    }
  };

  const handleRefreshScans = useCallback(async () => {
    if (!selectedProfile) return;
    setLoadingJobs(true);
    try {
      const [nextJobs, nextUrls] = await Promise.all([api.listScans(selectedProfile), api.listUrls(selectedProfile)]);
      setJobs(nextJobs);
      setUrls(nextUrls);
    } finally {
      setLoadingJobs(false);
    }
  }, [api, selectedProfile]);

  const urlColumns: readonly DataColumn<WatchedUrlRecord>[] = [
    {
      key: "url",
      header: "URL",
      render: (row) => (
        <div>
          <a href={row.url} target="_blank" rel="noreferrer" style={{ color: "var(--ops-accent)", wordBreak: "break-all" }}>
            {row.url}
          </a>
          <div style={{ fontSize: 11.5, color: "var(--ops-muted)", marginTop: 4 }}>
            種別: {row.web_page_type || "未判定"} / セレクタ: {row.css_selector_list.length} 件
          </div>
        </div>
      ),
    },
    {
      key: "updated",
      header: "更新日時 / Full日時",
      render: (row) => (
        <div style={{ fontSize: 12 }}>
          <div>更新: {row.updated_datetime || "-"}</div>
          <div style={{ color: "var(--ops-muted)" }}>Full: {row.full_scan_datetime || "-"}</div>
        </div>
      ),
    },
    {
      key: "image",
      header: "スクリーンショット",
      render: (row) =>
        row.image_filename && selectedProfile ? (
          <button
            type="button"
            className="ops-btn"
            style={{ padding: 4 }}
            onClick={() =>
              setLightbox({
                src: api.imagePath(selectedProfile, row.image_filename),
                caption: row.url,
              })
            }
          >
            <AuthImage
              client={client}
              srcPath={api.imagePath(selectedProfile, row.image_filename)}
              alt={row.url}
              style={{ width: 96, height: 60, objectFit: "cover", borderRadius: 4, display: "block" }}
            />
          </button>
        ) : (
          <span style={{ fontSize: 12, color: "var(--ops-muted)" }}>なし</span>
        ),
    },
    {
      key: "actions",
      header: "操作",
      render: (row) => (
        <button type="button" className="ops-btn ops-btn-danger" onClick={() => void handleDeleteUrl(row.url)}>
          削除
        </button>
      ),
    },
  ];

  return (
    <AppShell
      title="Web更新チェッカー"
      subtitle="Remote Ops Console"
      navItems={NAV_ITEMS}
      activeNavId={activeNav}
      onSelectNav={setActiveNav}
      onLogout={authEnabled ? logout : undefined}
      headerExtra={
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <select
            className="ops-select"
            style={{ width: "auto", minWidth: 130 }}
            value={selectedProfile}
            onChange={(e) => setSelectedProfile(e.target.value)}
            aria-label="プロファイル選択"
          >
            {profiles.length === 0 ? (
              <option value="">プロファイルなし</option>
            ) : (
              profiles.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))
            )}
          </select>
          <SyncStatusPill state={syncHandle.syncState} error={syncHandle.error} />
        </div>
      }
    >
      {activeNav === "urls" && (
        <div>
          <form className="ops-card" onSubmit={handleAddUrl} style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <input
              type="url"
              className="ops-input"
              style={{ flex: 1, minWidth: 240 }}
              value={newUrl}
              onChange={(e) => setNewUrl(e.target.value)}
              placeholder="https://example.com/news"
              aria-label="追加する監視URL"
            />
            <button type="submit" className="ops-btn ops-btn-primary" disabled={addingUrl || !selectedProfile}>
              {addingUrl ? "追加中..." : "URL を追加"}
            </button>
          </form>
          {urlError && <div className="ops-alert ops-alert-error">{urlError}</div>}
          <DataListView
            items={urls}
            columns={urlColumns}
            getKey={(item) => item.url}
            getSearchText={(item) => `${item.url} ${item.web_page_type} ${item.css_selector_list.join(" ")}`}
            searchPlaceholder="URL やページ種別で検索..."
            emptyMessage="監視対象 URL が登録されていません"
          />
        </div>
      )}

      {activeNav === "scans" && (
        <JobRunnerPanel
          title={`スキャン実行（${selectedProfile || "-"}）`}
          triggerLabel="スキャンを実行"
          jobs={jobs}
          loading={loadingJobs}
          onTrigger={() => api.startScan(selectedProfile)}
          onRefresh={handleRefreshScans}
        />
      )}

      {activeNav === "config" && configState && (
        <SchemaConfigEditor
          schema={WEB_CHEACKER_CONFIG_SCHEMA}
          value={configState.config}
          sourceLabel={configState.source}
          saving={savingConfig}
          onSave={async (nextCfg) => {
            setSavingConfig(true);
            try {
              const saved = await api.saveConfig(selectedProfile, nextCfg);
              setConfigState(saved);
            } finally {
              setSavingConfig(false);
            }
          }}
        />
      )}

      {activeNav === "logs" && (
        <LogTailViewer
          logs={logs}
          selectedLog={selectedLog}
          lines={logLines}
          totalLines={logTotalLines}
          tailCount={tailCount}
          loading={loadingLogs}
          onSelectLog={(name) => {
            setSelectedLog(name);
            void api.getLogTail(name, tailCount).then((detail) => {
              setLogLines(detail.lines);
              setLogTotalLines(detail.total_lines);
            });
          }}
          onChangeTailCount={(nextTail) => {
            setTailCount(nextTail);
            if (selectedLog) {
              void api.getLogTail(selectedLog, nextTail).then((detail) => {
                setLogLines(detail.lines);
                setLogTotalLines(detail.total_lines);
              });
            }
          }}
          onRefresh={loadLogs}
        />
      )}

      <ImageLightboxModal
        client={client}
        srcPath={lightbox?.src ?? null}
        caption={lightbox?.caption}
        onClose={() => setLightbox(null)}
      />
    </AppShell>
  );
}

export function WebCheackerConsole({ client, relayUrl }: WebCheackerConsoleProps) {
  return (
    <AuthGate client={client} title="Web更新チェッカー" subtitle="プロファイル設定・監視実行コンソール">
      {({ authEnabled, relayEnabled, logout }) => (
        <AuthenticatedConsole
          client={client}
          relayUrl={relayUrl}
          relayEnabled={relayEnabled}
          authEnabled={authEnabled}
          logout={logout}
        />
      )}
    </AuthGate>
  );
}
