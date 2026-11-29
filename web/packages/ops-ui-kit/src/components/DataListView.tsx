import { type ReactNode, useMemo, useState } from "react";

export interface DataColumn<T> {
  key: string;
  header: string;
  render: (item: T) => ReactNode;
}

export interface DataListViewProps<T> {
  items: readonly T[];
  columns: readonly DataColumn<T>[];
  getKey: (item: T) => string;
  getSearchText: (item: T) => string;
  searchPlaceholder?: string;
  emptyMessage?: string;
  toolbarExtra?: ReactNode;
}

export function DataListView<T>({
  items,
  columns,
  getKey,
  getSearchText,
  searchPlaceholder = "キーワードで絞り込み...",
  emptyMessage = "データがありません",
  toolbarExtra,
}: DataListViewProps<T>) {
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter((item) => getSearchText(item).toLowerCase().includes(q));
  }, [items, query, getSearchText]);

  return (
    <div>
      <div className="ops-card" style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
        <input
          type="search"
          className="ops-input"
          style={{ flex: 1, minWidth: 220 }}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={searchPlaceholder}
          aria-label="検索"
        />
        <span style={{ fontSize: 12.5, color: "var(--ops-muted)" }}>
          {filtered.length} / {items.length} 件
        </span>
        {toolbarExtra}
      </div>

      {filtered.length === 0 ? (
        <div className="ops-card" style={{ textAlign: "center", color: "var(--ops-muted)" }}>
          {emptyMessage}
        </div>
      ) : (
        <div className="ops-table-wrap">
          <table className="ops-table">
            <thead>
              <tr>
                {columns.map((col) => (
                  <th key={col.key}>{col.header}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filtered.map((item) => (
                <tr key={getKey(item)}>
                  {columns.map((col) => (
                    <td key={col.key}>{col.render(item)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
