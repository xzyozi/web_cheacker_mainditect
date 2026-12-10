import {
  AppShell,
  AuthGate,
  AuthImage,
  type CardGridCard,
  type CardGridSortOption,
  CardGridView,
  formatDateTime,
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
import {
  ConfigRevisionConflictError,
  type ProfileConfigResponse,
  type WatchedUrlRecord,
  WebCheackerApi,
} from "./api/webCheackerApi.js";
import { buildSectionPatches } from "./configPatch.js";
import { WEB_CHEACKER_CONFIG_SCHEMA } from "./schema/configSchema.js";
import { compareTimestampDesc, deriveScanStatus } from "./urlListView.js";

const NAV_ITEMS: readonly NavItem[] = [
  { id: "urls", label: "監視URL一覧" },
  { id: "scans", label: "スキャン実行・履歴" },
  { id: "config", label: "設定 (config.yaml)" },
  { id: "logs", label: "ログ閲覧" },
];

/** 監視URL一覧の1ページあたりの件数。列数 4 / 3 / 2 のいずれでも端数の行が出ない値 */
const URL_PAGE_SIZE = 24;

const URL_SORT_OPTIONS: readonly CardGridSortOption<WatchedUrlRecord>[] = [
  { id: "updated", label: "更新が新しい順", compare: (a, b) => compareTimestampDesc(a.updated_datetime, b.updated_datetime) },
  { id: "created", label: "登録が新しい順", compare: (a, b) => compareTimestampDesc(a.created_at, b.created_at) },
  {
    id: "host",
    label: "ホスト名順",
    compare: (a, b) => urlHostLabel(a.url).localeCompare(urlHostLabel(b.url)) || a.url.localeCompare(b.url),
  },
];

interface SyncSnapshotState {
  readonly lastProfile: string;
}

const syncReducer = (state: SyncSnapshotState): SyncSnapshotState => state;

/** カード見出し用にURLからホスト名を取り出す。解析できないURLはそのまま返す */
export function urlHostLabel(rawUrl: string): string {
  try {
    return new URL(rawUrl).hostname || rawUrl;
  } catch {
    return rawUrl;
  }
}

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
  const [copiedUrl, setCopiedUrl] = useState<string | null>(null);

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

  const getUrlCard = (row: WatchedUrlRecord): CardGridCard => ({
    title: urlHostLabel(row.url),
    subtitle: row.url,
    ariaLabel: `${row.url} の詳細を開く`,
    status: deriveScanStatus(row, new Date()),
    chips: [
      row.web_page_type || "未判定",
      ...(row.css_selector_list.length > 0 ? [`セレクタ ${row.css_selector_list.length}件`] : []),
    ],
    footer: `更新: ${formatDateTime(row.updated_datetime)}`,
    media:
      row.image_filename && selectedProfile ? (
        <AuthImage client={client} srcPath={api.imagePath(selectedProfile, row.image_filename)} alt={row.url} />
      ) : undefined,
  });

  const handleCopyUrl = async (targetUrl: string) => {
    try {
      await window.navigator?.clipboard?.writeText(targetUrl);
      setCopiedUrl(targetUrl);
      window.setTimeout(() => {
        setCopiedUrl((prev) => (prev === targetUrl ? null : prev));
      }, 1500);
    } catch {
      // クリップボードAPIが使えない環境では無視する
    }
  };

  const renderUrlDetail = (row: WatchedUrlRecord) => {
    const imagePath = row.image_filename && selectedProfile ? api.imagePath(selectedProfile, row.image_filename) : null;
    return (
      <>
        {imagePath ? (
          <button
            type="button"
            className="ops-btn"
            style={{ padding: 4 }}
            aria-label="スクリーンショットを拡大"
            onClick={() => setLightbox({ src: imagePath, caption: row.url })}
          >
            <AuthImage
              client={client}
              srcPath={imagePath}
              alt={row.url}
              style={{ width: "100%", maxHeight: 320, objectFit: "cover", objectPosition: "top", borderRadius: 6, display: "block" }}
            />
          </button>
        ) : (
          <div style={{ fontSize: 13, color: "var(--ops-muted)" }}>スクリーンショットなし</div>
        )}
        <dl className="ops-cg-detail-list">
          <dt>URL</dt>
          <dd>
            <a href={row.url} target="_blank" rel="noreferrer" style={{ color: "var(--ops-accent)" }}>
              {row.url}
            </a>
          </dd>
          <dt>ページ種別</dt>
          <dd>{row.web_page_type || "未判定"}</dd>
          <dt>更新日時</dt>
          <dd>{formatDateTime(row.updated_datetime)}</dd>
          <dt>Full日時</dt>
          <dd>{formatDateTime(row.full_scan_datetime)}</dd>
          <dt>登録日時</dt>
          <dd>{formatDateTime(row.created_at)}</dd>
          <dt>セレクタ</dt>
          <dd>
            {row.css_selector_list.length === 0 ? (
              "なし"
            ) : (
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                {row.css_selector_list.map((selector) => (
                  <li key={selector}>
                    <code>{selector}</code>
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </dl>
        {urlError && <div className="ops-alert ops-alert-error">{urlError}</div>}
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <button type="button" className="ops-btn" onClick={() => void handleCopyUrl(row.url)}>
            {copiedUrl === row.url ? "コピー済み" : "URL をコピー"}
          </button>
          <button type="button" className="ops-btn ops-btn-danger" onClick={() => void handleDeleteUrl(row.url)}>
            この URL を削除
          </button>
        </div>
      </>
    );
  };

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
          {urlError && <div className="ops-alert ops-alert-error">{urlError}</div>}
          <CardGridView
            items={urls}
            getKey={(item) => item.url}
            getSearchText={(item) => `${item.url} ${item.web_page_type} ${item.css_selector_list.join(" ")}`}
            getCard={getUrlCard}
            renderDetail={renderUrlDetail}
            getDetailTitle={(item) => urlHostLabel(item.url)}
            columns={4}
            sortOptions={URL_SORT_OPTIONS}
            pageSize={URL_PAGE_SIZE}
            panelTitle="検索・URL追加"
            collapseStorageKey="wcm.urls.panelCollapsed"
            searchPlaceholder="URL やページ種別で検索..."
            emptyMessage="監視対象 URL が登録されていません"
            panelExtra={
              <form onSubmit={handleAddUrl} style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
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
            }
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
          onCancel={async (jobId) => {
            await api.cancelScan(jobId);
          }}
        />
      )}

      {activeNav === "config" && configState && (
        <SchemaConfigEditor
          schema={WEB_CHEACKER_CONFIG_SCHEMA}
          value={configState.config}
          sourceLabel={configState.source}
          saving={savingConfig}
          onSave={async (nextCfg) => {
            const patches = buildSectionPatches(
              WEB_CHEACKER_CONFIG_SCHEMA,
              configState.config,
              configState.sections,
              nextCfg,
            );
            if (Object.keys(patches).length === 0) return;
            setSavingConfig(true);
            try {
              const saved = await api.patchConfig(selectedProfile, patches);
              setConfigState(saved);
            } catch (err) {
              if (err instanceof ConfigRevisionConflictError) {
                // 他の端末の変更を取り込んでから、利用者に確認し直してもらう
                setConfigState(await api.getConfig(selectedProfile));
              }
              throw err;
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
