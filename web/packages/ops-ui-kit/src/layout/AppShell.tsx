import { type ReactNode, useEffect, useState } from "react";

export interface NavItem {
  id: string;
  label: string;
}

export interface AppShellProps {
  title: string;
  subtitle?: string;
  navItems: readonly NavItem[];
  activeNavId: string;
  onSelectNav: (id: string) => void;
  headerExtra?: ReactNode;
  onLogout?: () => void;
  children: ReactNode;
}

export function AppShell({
  title,
  subtitle,
  navItems,
  activeNavId,
  onSelectNav,
  headerExtra,
  onLogout,
  children,
}: AppShellProps) {
  const [isDark, setIsDark] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem("ops_ui_theme");
      if (saved === "dark") return true;
      if (saved === "light") return false;
      return window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
    } catch {
      return false;
    }
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", isDark ? "dark" : "light");
    try {
      window.localStorage.setItem("ops_ui_theme", isDark ? "dark" : "light");
    } catch {
      // 無視
    }
  }, [isDark]);

  return (
    <div className="ops-shell">
      <aside className="ops-sidebar">
        <div>
          <h1 className="ops-brand-title">{title}</h1>
          {subtitle && <div className="ops-brand-sub">{subtitle}</div>}
        </div>
        <nav className="ops-nav" aria-label="メインナビゲーション">
          {navItems.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`ops-nav-btn ${activeNavId === item.id ? "active" : ""}`}
              onClick={() => onSelectNav(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>
        <div style={{ marginTop: "auto", display: "flex", flexDirection: "column", gap: 8 }}>
          <button type="button" className="ops-btn" onClick={() => setIsDark((prev) => !prev)}>
            {isDark ? "ライト表示" : "ダーク表示"}
          </button>
          {onLogout && (
            <button type="button" className="ops-btn" onClick={onLogout}>
              ログアウト
            </button>
          )}
        </div>
      </aside>

      <div className="ops-main-area">
        <header className="ops-topbar">
          <div style={{ fontWeight: 700, fontSize: 15 }}>
            {navItems.find((item) => item.id === activeNavId)?.label ?? title}
          </div>
          <div className="ops-topbar-actions">
            {headerExtra}
            <button
              type="button"
              className="ops-btn"
              onClick={() => setIsDark((prev) => !prev)}
              aria-label="テーマ切替"
            >
              {isDark ? "Light" : "Dark"}
            </button>
            {onLogout && (
              <button type="button" className="ops-btn" onClick={onLogout}>
                ログアウト
              </button>
            )}
          </div>
        </header>
        <main className="ops-content">{children}</main>
      </div>

      <nav className="ops-mobile-nav" aria-label="モバイルナビゲーション">
        {navItems.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`ops-nav-btn ${activeNavId === item.id ? "active" : ""}`}
            onClick={() => onSelectNav(item.id)}
          >
            {item.label}
          </button>
        ))}
      </nav>
    </div>
  );
}
