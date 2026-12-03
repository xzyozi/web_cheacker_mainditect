---
title: "ADR-003: Web管理画面の閉域公開方式・control-sync-ui連携・SQLite部分移行"
document_type: "architecture_decision_record"
document_number: "ADR-003"
document_role: "rationale"
ssot_scope: "decision_rationale"
status: "superseded"
version: "1.1"
created_at: "2026-11-29"
updated_at: "2026-12-03"
author: "xzyozi"
owner: "xzyozi"
purpose: "Web更新チェッカーの管理画面公開（#104）にあたり、Tailscale閉域公開＋Bearer認証、control-sync-ui組み込み、およびSQLite/ファイル併用の方針と理由を記録するため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../README.md）"
  - "用語集（相対パス: ../../CONTEXT.md）"
  - "WCM-BD-001 基本設計書（相対パス: ../design/WCM-BD-001_基本設計書.md）"
  - "WCM-DS-001 データ構造仕様書（相対パス: ../design/WCM-DS-001_データ構造仕様書.md）"
  - "ADR-004 管理画面の業務データの正本と変更の配信、閉域公開の認証（相対パス: ./ADR-004_web-ui-data-ownership-and-change-notification.md）"
---

# ADR-003: Web管理画面の閉域公開方式・control-sync-ui連携・SQLite部分移行

| 項目           | 内容                         |
| :------------- | :--------------------------- |
| ステータス     | superseded（ADR-004 で置換） |
| 決定日         | 2026-11-29                   |
| 決定者・承認者 | xzyozi                       |
| 置換元ADR      | なし                         |

## 1. 背景・課題

- **背景**: 管理用の独立HTML（`cheacker_tool.html`）はローカルフォルダ選択（File System Access API）に依存し、外部端末からの参照や `src/web-cheackerV3.py` の画面実行ができなかった（#104）。また `cheacker_url.json` はプロセス間ロックを持たず、Web UI 編集とスキャン実行が重なると後勝ち上書きで状態が失われるリスクがあった（`WCM-DS-001` §4.2）。
- **要求・制約**:
  - 自分専用のPC・スマートフォン等から、設定閲覧・URL管理・スクリーンショット参照・ログ確認・手動スキャン実行ができること。
  - パブリックリポジトリであり、かつ個人の監視URLや `mail.yaml` 認証情報をインターネットへ露出させないこと。
  - `libs/control-sync-ui`（`v0.2.0`）をサブモジュールとして活用できること。

## 2. 決定

1. **アクセス境界と認証**:
   - 実行マシン（Python `web-cheackerV3.py` 稼働PC）上に Web API と UI 配信、および `@csu/relay` を同居させ、外部からの到達経路は **Tailscale（閉域 VPN、必要に応じ `tailscale serve`）** を基本とする。
   - アプリケーション層にも **フェイルクローズの Bearer トークン / ログイン認証**（環境変数設定必須、未設定時は `--allow-insecure-local` かつループバック限定以外で起動拒否）を実装し、二重で保護する。
2. **データ保存の切り分け（SQLite ＋ 既存ファイル併用）**:
   - **SQLite (`data/web_cheacker.db`) へ移行・新規管理**:
     - URL 監視一覧・スキャン状態（`urls` テーブル。初回は `users/<名前>/cheacker_url.json` から自動取込し、CLI 実行前後で双方向同期）
     - 実行ジョブ履歴・二重起動排他（`scan_jobs` テーブル。`BEGIN IMMEDIATE` により同一プロファイルの多重実行を防止）
     - 将来の `@csu/relay` `RelayStorePort` 永続状態（`relay_rooms`, `relay_events`）
   - **ファイルのまま維持**:
     - `users/<名前>/config.yaml` および `users/config.yaml`
     - `users/<名前>/mail.yaml`（API 経由では読み書き・返却しない）
     - 永続スクリーンショット画像（`users/<名前>/data/images/*.png`）
     - 詳細ログファイル（`log/web-chk_*.log`）
3. **UI スコープ**:
   - `cheacker_tool.html` のうち汎用の Material Manager 固有要素（`prompts.json` 等）は引き継がず、Web 更新チェッカー専用 UI として整理する。

## 3. 理由・代替案

### 採用理由

1. Tailscale によりルーターのポート開放・公開インターネットへの管理画面露出を避けつつ、アプリ層認証で多層防御ができる。
2. Python 標準ライブラリの `sqlite3`（WAL モード + `BEGIN IMMEDIATE`）により追加 DB サーバーなしでプロセス間排他とジョブ管理を実現でき、`cheacker_url.json` との同期により既存 CLI とも互換を保てる。

### 代替案

| 代替案                                           | 利点                         | 欠点・リスク                                                                  | 採用しなかった理由                                               |
| :----------------------------------------------- | :--------------------------- | :---------------------------------------------------------------------------- | :--------------------------------------------------------------- |
| インターネット直公開（Caddy/Nginx＋ログイン）    | クライアント端末にアプリ不要 | 攻撃面が公開され総当たり・脆弱性対応負荷が高い                                | 個人運用であり閉域 VPN の方が安全性・保守性ともに優れる          |
| `cheacker_url.json` のみのままファイルロック追加 | スキーマ移行が不要           | Web 編集と定期実行の同時更新制御やジョブ履歴管理が煩雑、OS 間ロック差異もある | ジョブ履歴と整合性のために SQLite のトランザクションが適している |

## 4. 影響・トレードオフ

- **利点**: 同一プロファイルの二重スキャン防止、ジョブ状態の可視化、安全な閉域リモート操作、既存 CLI 互換の両立。
- **欠点・コスト**: 実行側マシンをスリープさせない運用が必要。`cheacker_url.json` と SQLite の同期境界をテストで担保する必要がある。
- **影響を受ける正本文書**: 今後の UI / Relay 実装完了時に `WCM-BD-001`・`WCM-DD-001`・`WCM-DS-001`（対象範囲、Web UI / SQLite / 排他制御）を更新する。
- **移行・ロールバック**: 既存の `cheacker_url.json` は引き続き残るため、Web API を止めれば従来の CLI 単体運用へ即座に戻せる。
- **セキュリティ・運用上の影響**:
  - `mail.yaml` の秘密情報は Web API で返却・更新対象にしない。
  - `WCM_TOKEN_SECRET` を未設定のまま起動すると起動ごとに乱数シークレットが生成されるため、サーバー再起動のたびに発行済み Bearer トークンが全失効する。再起動を跨いでセッションを維持する場合は `WCM_TOKEN_SECRET` を固定設定する。
  - ブラウザ側の Bearer トークン保持は `@ops-ui/kit` の `localStorage`（`createLocalTokenStore`）を使用する。XSS によりトークンが読み取られるリスクがあるため、`localStorage` 採用は Tailscale 閉域 VPN 内の個人運用であることを前提に許容する（静的 HTML 応答へ `X-Content-Type-Options: nosniff` を付与し、将来の多人数・公開運用時は `sessionStorage` または `HttpOnly` Cookie 方式へ切り替える）。

## 5. 関連文書・後続作業

- **要求・Issue**: [Issue #104](https://github.com/xzyozi/web_cheacker_mainditect/issues/104)
- **現在の仕様**: [WCM-BD-001](../design/WCM-BD-001_基本設計書.md)、[WCM-DS-001](../design/WCM-DS-001_データ構造仕様書.md)
- **実装・検証タスク**: SQLite ストア・Web API 実装（本ステップ） → `web/` React + TypeScript UI と `@csu/relay` 統合（次ステップ）
- **後続ADR**: [ADR-004](./ADR-004_web-ui-data-ownership-and-change-notification.md)（本 ADR を置き換える。2.1 で引き継ぐ決定を明記している）

## 6. 例外・見直し条件（必要な場合のみ）

- **例外・適用差異**: なし。
- **見直し条件**: 複数人への公開や Tailscale 非対応端末からの接続が必須となった場合は、Cloudflare Tunnel（Access）等の導入を再検討する。
- **見直し時期**: UI 実装完了後の実運用評価時。

## 7. 作成完了チェック

- [x] この判断がADRを必要とする重要度か確認した。
- [x] 背景、決定、理由、代替案、影響を記入した。
- [x] 現在の仕様を定義する正本文書へのリンクを設定した。
- [x] 判断変更時は本書を削除せず、後継ADRを作成する方針を確認した。
- [x] 機密情報や認証情報を記載していない。

## 8. 改訂履歴 (Change Log)

| 版数    | 改訂日     | 変更者 | 変更内容・変更理由 (Why)                                                            |
| :------ | :--------- | :----- | :---------------------------------------------------------------------------------- |
| Rev.1.0 | 2026-11-29 | xzyozi | #104 の設計方針確定に伴い新規作成                                                   |
| Rev.1.1 | 2026-12-03 | xzyozi | ADR-004 の承認により置き換えられたため、ステータスを superseded にし、後続ADRを記載 |
