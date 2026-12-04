import { type CSSProperties, type ReactNode, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

/**
 * カード1枚に表示する内容。Civitai のフィードカード構成（画像全面 + 上部チップ + 下部グラデーション上のタイトル）に対応する。
 * docs/analysis/UIフォーマット_カードグリッド.md の「カード構成」を参照。
 */
export interface CardGridCard {
  /** 下部オーバーレイの太字タイトル（最大3行で省略） */
  title: string;
  /** タイトル下の補足（1〜2行で省略） */
  subtitle?: string;
  /** カード全面に敷く画像。未指定時はタイトル頭文字のプレースホルダを表示する */
  media?: ReactNode;
  /** 左上に並べる情報チップ（種別など意味のある値だけを渡す） */
  chips?: readonly string[];
  /** 下部オーバーレイ最下段の補足（更新日時など） */
  footer?: ReactNode;
  /** メディア左上に重ねる状態バッジ（更新あり・未チェックなど）。色は tone で選ぶ */
  status?: CardGridStatus;
  /** カードのアクセシブル名。未指定時は title を使う */
  ariaLabel?: string;
}

export interface CardGridStatus {
  label: string;
  /** info=目立たせる / ok=問題なし / warn=要確認 / muted=控えめ */
  tone: "info" | "ok" | "warn" | "muted";
}

export interface CardGridSortOption<T> {
  id: string;
  label: string;
  compare: (a: T, b: T) => number;
}

export interface CardGridViewProps<T> {
  items: readonly T[];
  getKey: (item: T) => string;
  getSearchText: (item: T) => string;
  getCard: (item: T) => CardGridCard;
  /** カードクリック時に右ドロワーへ出す詳細。close で閉じられる */
  renderDetail: (item: T, close: () => void) => ReactNode;
  /** 詳細ドロワーの見出し。未指定時はカードの title */
  getDetailTitle?: (item: T) => string;
  /** 最大列数（既定 4）。画面幅がカード最小幅を下回ると自動で減る */
  columns?: number;
  /** カード最小幅 px（既定 220） */
  minCardWidth?: number;
  /** カード縦横比（CSS aspect-ratio。既定 "7 / 9" = Civitai portrait） */
  aspectRatio?: string;
  searchPlaceholder?: string;
  emptyMessage?: string;
  /** 検索パネル内に追加するフォームなど（最小化時は一緒に隠れる） */
  panelExtra?: ReactNode;
  /** 検索パネルの見出し */
  panelTitle?: string;
  /** 指定時は検索パネルの最小化状態を localStorage に保存する */
  collapseStorageKey?: string;
  defaultCollapsed?: boolean;
  /** 並び順の選択肢。指定すると検索パネルの上部バーに選択欄を出す。先頭が初期の並び順。未指定時は渡された順のまま */
  sortOptions?: readonly CardGridSortOption<T>[];
  /** 1ページの件数。指定し、絞り込み後の件数がこれを超えるときだけページ送りを出す。未指定時は全件を表示する */
  pageSize?: number;
}

function readCollapsed(storageKey: string | undefined, fallback: boolean): boolean {
  if (!storageKey || typeof window === "undefined") return fallback;
  try {
    const raw = window.localStorage.getItem(storageKey);
    return raw === null ? fallback : raw === "1";
  } catch {
    return fallback;
  }
}

function writeCollapsed(storageKey: string | undefined, collapsed: boolean): void {
  if (!storageKey || typeof window === "undefined") return;
  try {
    window.localStorage.setItem(storageKey, collapsed ? "1" : "0");
  } catch {
    // 保存できない環境（プライベートモード等）では状態を保持しないだけにする
  }
}

function initialOf(title: string): string {
  const trimmed = title.trim();
  return trimmed ? trimmed.charAt(0).toUpperCase() : "?";
}

export function CardGridView<T>({
  items,
  getKey,
  getSearchText,
  getCard,
  renderDetail,
  getDetailTitle,
  columns = 4,
  minCardWidth = 240,
  aspectRatio = "16 / 9",
  searchPlaceholder = "キーワードで絞り込み...",
  emptyMessage = "データがありません",
  panelExtra,
  panelTitle = "検索",
  collapseStorageKey,
  defaultCollapsed = false,
  sortOptions,
  pageSize,
}: CardGridViewProps<T>) {
  const baseId = useId();
  const [query, setQuery] = useState("");
  const [collapsed, setCollapsed] = useState(() => readCollapsed(collapseStorageKey, defaultCollapsed));
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [sortId, setSortId] = useState<string>(() => sortOptions?.[0]?.id ?? "");
  const [page, setPage] = useState(1);
  const lastTriggerRef = useRef<HTMLElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const drawerRef = useRef<HTMLElement | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const matched = q ? items.filter((item) => getSearchText(item).toLowerCase().includes(q)) : [...items];
    const sort = sortOptions?.find((option) => option.id === sortId) ?? sortOptions?.[0];
    // Array.prototype.sort は安定なので、比較が 0 の項目は渡された順を保つ
    return sort ? matched.sort(sort.compare) : matched;
  }, [items, query, getSearchText, sortOptions, sortId]);

  const size = pageSize !== undefined && pageSize > 0 ? Math.floor(pageSize) : 0;
  const pagingEnabled = size > 0 && filtered.length > size;
  const totalPages = pagingEnabled ? Math.ceil(filtered.length / size) : 1;
  // 絞り込みや削除で総ページ数が減っても、存在しないページを指さない
  const currentPage = Math.min(page, totalPages);
  const visible = useMemo(
    () => (pagingEnabled ? filtered.slice((currentPage - 1) * size, currentPage * size) : filtered),
    [filtered, pagingEnabled, currentPage, size],
  );

  // 一覧の再取得で選択中の項目が消えた場合（削除後など）はドロワーを閉じる
  const selectedItem = useMemo(
    () => (selectedKey === null ? undefined : items.find((item) => getKey(item) === selectedKey)),
    [items, selectedKey, getKey],
  );

  const closeDetail = useCallback(() => {
    setSelectedKey(null);
    lastTriggerRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!selectedItem) return;
    closeButtonRef.current?.focus();
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // 詳細の上に別のモーダル（画像ライトボックス等）が重なっている間は、そちらだけを閉じさせる
      const modals = document.querySelectorAll('[aria-modal="true"]');
      if (modals.length > 0 && modals[modals.length - 1] !== drawerRef.current) return;
      closeDetail();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedItem, closeDetail]);

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      writeCollapsed(collapseStorageKey, !prev);
      return !prev;
    });
  };

  const gridStyle = {
    "--ops-cg-cols": String(Math.max(1, Math.floor(columns))),
    "--ops-cg-min": `${minCardWidth}px`,
  } as CSSProperties;

  const panelBodyId = `${baseId}-panel`;
  const drawerTitleId = `${baseId}-title`;
  const trimmedQuery = query.trim();

  return (
    <div className="ops-cg">
      <section className="ops-card ops-cg-panel" aria-label={`${panelTitle}パネル`}>
        <div className="ops-cg-panel-bar">
          <button
            type="button"
            className="ops-btn ops-cg-toggle"
            aria-expanded={!collapsed}
            aria-controls={panelBodyId}
            onClick={toggleCollapsed}
          >
            {collapsed ? `${panelTitle}を開く` : `${panelTitle}を最小化`}
          </button>
          <span className="ops-cg-count">
            {filtered.length} / {items.length} 件
          </span>
          {sortOptions && sortOptions.length > 0 && (
            <label className="ops-cg-sort">
              <span>並び順</span>
              <select
                className="ops-select"
                value={sortId}
                onChange={(e) => {
                  setSortId(e.target.value);
                  setPage(1);
                }}
              >
                {sortOptions.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          {collapsed && trimmedQuery && (
            <span className="ops-cg-active-query">
              絞り込み中: {trimmedQuery}
              <button
                type="button"
                className="ops-btn ops-cg-clear"
                onClick={() => {
                  setQuery("");
                  setPage(1);
                }}
              >
                解除
              </button>
            </span>
          )}
        </div>
        {!collapsed && (
          <div id={panelBodyId} className="ops-cg-panel-body">
            <input
              type="search"
              className="ops-input"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setPage(1);
              }}
              placeholder={searchPlaceholder}
              aria-label="検索"
            />
            {panelExtra}
          </div>
        )}
      </section>

      {filtered.length === 0 ? (
        <div className="ops-card" style={{ textAlign: "center", color: "var(--ops-muted)" }}>
          {emptyMessage}
        </div>
      ) : (
        <ul className="ops-cg-grid" style={gridStyle}>
          {visible.map((item) => {
            const key = getKey(item);
            const card = getCard(item);
            return (
              <li key={key} className="ops-cg-cell">
                <button
                  type="button"
                  className="ops-cg-card"
                  aria-label={card.ariaLabel ?? card.title}
                  aria-haspopup="dialog"
                  onClick={(e) => {
                    lastTriggerRef.current = e.currentTarget;
                    setSelectedKey(key);
                  }}
                >
                  <span className="ops-cg-media" style={{ aspectRatio }} aria-hidden={card.media ? undefined : true}>
                    {card.media ?? <span className="ops-cg-placeholder">{initialOf(card.title)}</span>}
                  </span>
                  {card.status && (
                    <span className={`ops-badge ops-badge-${card.status.tone} ops-cg-status`}>{card.status.label}</span>
                  )}
                  <span className="ops-cg-body">
                    <span className="ops-cg-title">{card.title}</span>
                    {card.subtitle && <span className="ops-cg-subtitle">{card.subtitle}</span>}
                    {card.chips && card.chips.length > 0 && (
                      <span className="ops-cg-chips">
                        {card.chips.map((chip) => (
                          <span key={chip} className="ops-cg-chip">
                            {chip}
                          </span>
                        ))}
                      </span>
                    )}
                    {card.footer && <span className="ops-cg-footer">{card.footer}</span>}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {pagingEnabled && (
        <nav className="ops-cg-pager" aria-label="ページ送り">
          <button type="button" className="ops-btn" disabled={currentPage <= 1} onClick={() => setPage(currentPage - 1)}>
            前へ
          </button>
          <span className="ops-cg-page-info">
            {currentPage} / {totalPages} ページ
          </span>
          <button
            type="button"
            className="ops-btn"
            disabled={currentPage >= totalPages}
            onClick={() => setPage(currentPage + 1)}
          >
            次へ
          </button>
        </nav>
      )}

      {selectedItem !== undefined && (
        <div className="ops-cg-drawer-backdrop" onClick={closeDetail}>
          <aside
            ref={drawerRef}
            className="ops-cg-drawer"
            role="dialog"
            aria-modal="true"
            aria-labelledby={drawerTitleId}
            onClick={(e) => e.stopPropagation()}
          >
            <header className="ops-cg-drawer-head">
              <h2 id={drawerTitleId} className="ops-cg-drawer-title">
                {getDetailTitle ? getDetailTitle(selectedItem) : getCard(selectedItem).title}
              </h2>
              <button ref={closeButtonRef} type="button" className="ops-btn" onClick={closeDetail}>
                閉じる
              </button>
            </header>
            <div className="ops-cg-drawer-body">{renderDetail(selectedItem, closeDetail)}</div>
          </aside>
        </div>
      )}
    </div>
  );
}
