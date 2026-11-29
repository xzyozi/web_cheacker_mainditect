import { useEffect, useState } from "react";
import type { OpsApiClient } from "../client/apiClient.js";

export interface AuthImageProps {
  client: OpsApiClient;
  srcPath: string;
  alt: string;
  onClick?: () => void;
  style?: React.CSSProperties;
}

export function AuthImage({ client, srcPath, alt, onClick, style }: AuthImageProps) {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    let createdUrl: string | null = null;
    setFailed(false);
    setObjectUrl(null);

    client
      .fetchObjectUrl(srcPath, controller.signal)
      .then((url) => {
        createdUrl = url;
        setObjectUrl(url);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setFailed(true);
      });

    return () => {
      controller.abort();
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [client, srcPath]);

  if (failed) {
    return <span style={{ fontSize: 12, color: "var(--ops-muted)" }}>画像取得不可</span>;
  }
  if (!objectUrl) {
    return <span style={{ fontSize: 12, color: "var(--ops-muted)" }}>読込中...</span>;
  }
  return <img src={objectUrl} alt={alt} onClick={onClick} style={style} />;
}

export interface ImageLightboxModalProps {
  client: OpsApiClient;
  srcPath: string | null;
  caption?: string;
  onClose: () => void;
}

export function ImageLightboxModal({ client, srcPath, caption, onClose }: ImageLightboxModalProps) {
  useEffect(() => {
    if (!srcPath) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [srcPath, onClose]);

  if (!srcPath) return null;

  return (
    <div className="ops-modal-backdrop" onClick={onClose} role="dialog" aria-modal="true" aria-label="画像プレビュー">
      <div className="ops-modal-body" onClick={(e) => e.stopPropagation()}>
        <AuthImage client={client} srcPath={srcPath} alt={caption ?? "Preview"} />
        <div style={{ display: "flex", gap: 12, alignItems: "center", color: "#fff" }}>
          {caption && <span style={{ fontSize: 13 }}>{caption}</span>}
          <button type="button" className="ops-btn" onClick={onClose}>
            閉じる
          </button>
        </div>
      </div>
    </div>
  );
}
