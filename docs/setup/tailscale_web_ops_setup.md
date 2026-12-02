---
title: "Tailscale 閉域公開・汎用管理UI基盤 セットアップ手順書"
document_type: "environment_setup_procedure"
document_role: "procedure"
ssot_scope: "environment"
status: "draft"
version: "1.1"
created_at: "2026-11-29"
updated_at: "2026-12-01"
author: "xzyozi"
owner: "xzyozi"
purpose: "任意のローカルWebアプリ・バックエンドAPIをTailscale閉域HTTPS配下にパス識別子付きで安全に公開し、汎用UIキット・同期リレー・常駐起動まで構築する汎用手順を定義するため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../README.md）"
  - "Python プロジェクト環境構築手順書 (uv版)（相対パス: ./python_setup.md）"
  - "ドキュメント検証スクリプト運用（相対パス: ./doc_validation.md）"
---

# Tailscale 閉域公開・汎用管理UI基盤 セットアップ手順書

本ドキュメントは、特定のプロジェクトに依存せず、**ローカル PC 上で動作する Web 管理画面・API・リアルタイム同期サーバーを、自分のスマートフォンや別 PC から安全に利用する**ための汎用的な環境構築手順および設計ガイドです。

---

## 1. 全体アーキテクチャと責務分離

インターネットへのポート開放や公開ログイン画面の露出を避けるため、**閉域 VPN（Tailscale）** と **アプリ層認証（Bearer / PBKDF2）** を組み合わせます。また、将来複数のツール・アプリを 1 台のホストへ同居できるよう、責務を次の 3 層に分離します。

```mermaid
flowchart LR
    Client["別端末ブラウザ (Android / iOS / 別PC)"] -->|"Tailscale VPN HTTPS :443"| GW["ホスト側ゲートウェイ (tailscale serve --set-path)"]
    GW -->|"/app-a/..."| AppA["アプリ A (127.0.0.1:port-a/app-a)"]
    GW -->|"/app-b/..."| AppB["アプリ B (127.0.0.1:port-b/app-b)"]
    AppA --> StoreA[("アプリA用 DB / ファイル")]
    AppA -.->|"任意: SSE同期"| RelayA["Relay サーバー (@csu/relay)"]
    UIKit["共通UIキット / 同期ライブラリ (@ops-ui/kit / control-sync-ui)"] -.->|"部品として利用"| AppA
    UIKit -.->|"部品として利用"| AppB
```

| 層 | 役割 | 守るべき境界 |
| :--- | :--- | :--- |
| **汎用ライブラリ / UI キット層**<br>(`control-sync-ui` / `@ops-ui/kit` 等) | 同期プロトコル・認証 UI・汎用設定エディタ等の部品提供 | 特定アプリの業務ロジックや URL 識別子を持たない |
| **個別アプリ層**<br>(API + Web UI + 専用 DB) | 機能本体の提供、`--base-path /<app-id>` 指定時にサブパス配下で自己完結動作すること | 他アプリの存在や全体ルーティングを知らない |
| **ホスト側ゲートウェイ層**<br>(`tailscale serve` 等) | 単一ホスト名 `https://<node>.<tailnet>.ts.net/` のパスごとにバックエンドへ転送 | アプリ内部のデータ保存や認証ロジックへ立ち入らない |

> [!TIP]
> **識別子の設計ルール**: 外部から開く HTTPS ポート（`:443`）を増やさず、**URL パス識別子（`https://<node>.<tailnet>.ts.net/<service-id>/`）** で機能を切り分けることで、将来どの端末のホーム画面／ブックマークからも一貫した URL 体系で管理できます。

---

## 2. ホスト（サーバー稼働 PC）側のセットアップ

### 2.1 Tailscale の導入と接続

#### macOS の場合

1. **導入方法**
   - 公式サイト（`https://pkgs.tailscale.com/stable/`）のスタンドアロン `.zip`（または `.pkg` / Mac App Store）を入手し、`/Applications/Tailscale.app` へ配置します。
   - `.zip` 展開時は署名保持のため `ditto -xk Tailscale-<ver>-macos.zip /Applications/` を推奨します。
2. **初回許可（システム拡張・VPN 構成）**
   - `Tailscale.app` を起動し、**システム設定 → プライバシーとセキュリティ** の「セキュリティ」欄から **Tailscale Network Extension** の読み込みを **「許可」** します。
   - 「VPN 構成の追加」ダイアログが出たら **「許可」** をクリックして OS パスワード / Touch ID で認証します。
   - 正常状態の確認コマンド:
     ```sh
     systemextensionsctl list
     # 対象行が [activated enabled] になっていれば有効化済み
     ```
3. **ログイン**: メニューバーの Tailscale アイコン → **Log in** からサインインします。
4. **ターミナル用 `tailscale` コマンド（CLI ラッパー）の作成**
   - macOS 版スタンドアロン `Tailscale.app` はバイナリを **シンボリックリンク** として呼び出すと `bundleIdentifier` 解決エラーになるため、必ず `exec` ラッパースクリプト（例: `~/.local/bin/tailscale`）を作成します（アプリ側メニュー「Install Tailscale CLI...」でも `/usr/local/bin/tailscale` へ同様のスクリプトが生成されます）。

   ```sh
   mkdir -p ~/.local/bin
   cat <<'EOF' > ~/.local/bin/tailscale
   #!/bin/sh
   exec /Applications/Tailscale.app/Contents/MacOS/Tailscale "$@"
   EOF
   chmod +x ~/.local/bin/tailscale

   tailscale version
   tailscale status
   ```

#### Linux（Ubuntu / Debian 等）の場合

```sh
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
tailscale status
```

---

### 2.2 Node.js LTS の導入（Web UI / Relay を使う場合）

OS パッケージマネージャ（古い OS 上の Homebrew 等）でソースビルドが走る環境では、公式のビルド済み tarball をユーザーディレクトリへ配置すると高速で再現性が高くなります。

```sh
# 例: macOS arm64 / Node.js v22 LTS を ~/.local へ配置
NODE_VER="v22.23.5"
ARCH="darwin-arm64"   # Linux x64 の場合は linux-x64
curl -fSLO "https://nodejs.org/dist/${NODE_VER}/node-${NODE_VER}-${ARCH}.tar.gz"
tar -xzf "node-${NODE_VER}-${ARCH}.tar.gz" -C ~/.local
ln -sf ~/.local/node-${NODE_VER}-${ARCH}/bin/{node,npm,npx,corepack} ~/.local/bin/
node -v && npm -v
```

* `~/.local/bin` が `PATH` の先頭側に入っていることを `~/.zprofile` や `~/.bashrc` で確認してください。

---

### 2.3 Git サブモジュール・Web ワークスペースの初期化

Git サブモジュール（共通同期ライブラリ等）を含むリポジトリを扱う場合は、サブモジュール取得後に **「サブモジュール → 共通 UI キット → アプリ本体」** の順でビルドします。

```sh
git submodule update --init --recursive

# 1. サブモジュール側をビルド（ワークスペース型定義の生成）
npm --prefix libs/<submodule-name> ci
npm --prefix libs/<submodule-name> run build

# 2. Web UI / Node サービス側をビルド
npm --prefix web ci
npm --prefix web run typecheck
npm --prefix web run build
```

---

## 3. クライアント（スマートフォン / 別 PC）側のセットアップ

### Android の場合

1. Google Play ストアから公式 **「Tailscale」**（提供元: `Tailscale Inc.`）をインストールします。
2. ホスト PC と **同じアカウント** でサインインします。
3. 初回の VPN 接続許可ダイアログで **「OK」** をタップし、**Connected** にします。

### 別 PC / iOS の場合

- 各 OS の公式 Tailscale アプリを入れ、**ホスト PC と同じアカウント** で接続します。
- ホスト側で `tailscale status` を実行し、端末名と `100.x.y.z` IP が表示されればトンネル疎通準備完了です。

---

## 4. アプリ側の推奨要件（閉域運用 × サブパス対応）

各リポジトリで管理画面・API を実装する際は、以下を標準要件とすると安全に他ツールと並べて運用できます。

### 4.1 認証（フェイルクローズ原則）

Tailscale 内であっても多層防御のためアプリ層認証を実装し、**ループバック（`127.0.0.1`）を含むすべての待ち受けにおいて、秘密情報が未設定の状態ではサーバーを起動できない（常時フェイルクローズ）** 設計にします。

| 環境変数（例） | 用途 | 運用上の注意 |
| :--- | :--- | :--- |
| `<PREFIX>_AUTH_PASSWORD_HASH` | ログイン用パスワードのハッシュ（PBKDF2 等） | 生パスワードではなくハッシュ値を環境変数／秘密ファイルに保存する |
| `<PREFIX>_AUTH_TOKEN` | リレー連携・API 自動実行用の静的 Bearer トークン | ランダム長文トークンを使用し、`hmac.compare_digest` 等の定数時間比較で検証する |
| `<PREFIX>_TOKEN_SECRET` | ログイン発行済みステートレストークンの HMAC 署名鍵 | **未設定だと起動ごとに乱数生成され、サーバー再起動のたびに全ブラウザで再ログインが必要になる** |
| `<PREFIX>_BASE_PATH` | マウントする URL 識別子（例: `/<app-id>`） | パス設定時にルート `/` を占有しないための設定 |

### 4.2 サブパス識別子（`/<app-id>/`）で動かすための実装チェックリスト

`tailscale serve --set-path /<app-id> http://127.0.0.1:<port>/<app-id>` で複数アプリを 1 つのドメインに同居させるには、アプリ側が次の 4 点を満たす必要があります。

1. **フロントエンドビルドの相対パス化**: Vite 等のバンドラで `base: "./"` を設定し、アセット参照を `./assets/...` にする。
2. **ベースパス設定 (`--base-path`)**: バックエンドで `--base-path /<app-id>` を受け取り、API・SSE/WS・静的配信の全ルートを `/<app-id>` 配下にマウントする。
3. **末尾スラッシュの正規化**: `GET /<app-id>`（末尾 `/` なし）へアクセスされた際は `/<app-id>/` へ `302` リダイレクトし、ブラウザの相対パス解決が親ディレクトリへずれるのを防ぐ。
4. **`<base>` とベース URL 解決**: 配信する `index.html` の `<head>` へ `<base href="/<app-id>/" />` と `<meta name="...-base-path" content="/<app-id>" />` を挿入し、API クライアントや EventSource/Fetch の基準パスを自動解決する。

---

## 5. Tailscale Serve による閉域 HTTPS 公開手順

ホスト PC 上でバックエンドを **`127.0.0.1` のみ** で待ち受けさせ、Tailscale のリバースプロキシ（`tailscale serve`）で外向けに HTTPS 公開します。

### 手順 1: 空きポートと自身の Tailnet URL を確認する

Docker や他ツールが `8080` 番等を占有している場合が多いため、起動前に必ず空きポートを確認します。

```sh
lsof -i :8090
tailscale status --json | grep -E "MagicDNSSuffix|DNSName"
```

### 手順 2: パス識別子付きで `tailscale serve` を登録する

```sh
# 例: /<app-id> をローカルの 127.0.0.1:8090/<app-id> へ中継する
tailscale serve --bg --set-path /<app-id> http://127.0.0.1:8090/<app-id>

# 設定確認
tailscale serve status
```

* 初回実行時のみ `Serve is not enabled on your tailnet. To enable, visit: https://login.tailscale.com/f/serve?...` と表示される場合があるため、ブラウザでそのリンクを開いて Serve 機能を有効化してください。
* 有効化すると、以降は `https://<ホスト名>.<tailnet名>.ts.net/<app-id>/` で Tailnet 内専用の HTTPS（Let's Encrypt 自動証明書）が利用可能になります。
* 別機能を追加する場合は、別ポート（例 `8091`）でバックエンドを起動し、同様に `tailscale serve --bg --set-path /<app-b> http://127.0.0.1:8091/<app-b>` を追加します（外部 URL はどちらもポート `443` のまま）。

### 設定の削除・リセット

```sh
# すべての中継設定をクリアする場合
tailscale serve reset
# または 443 のプロキシを停止する場合
tailscale serve --https=443 off
```

---

## 6. 再起動後も設定を維持する（環境ファイル・常駐起動）

毎回手入力でパスワードを設定し直す必要をなくすため、秘密情報は **Git 管理外のファイル（`.gitignore` 対象）** に 1 度だけ保存します。

### 6.1 秘密情報ファイルの準備（例: `data/web_server.env` 等）

* リポジトリの `.gitignore` に含まれるディレクトリ（例: `data/` やホームディレクトリの `~/.config/<app-name>/server.env`）へ保存します。
* **重要**: パスワードは生文字ではなく、アプリ側のハッシュ生成関数等で生成した PBKDF2 ハッシュ文字列を設定してください。トークン秘密鍵も固定値にしておくとサーバー再起動後も再ログイン不要になります。
* **シングルクォート必須の注意**: `pbkdf2_sha256$200000$...` には `$` が含まれます。`launchd` 等から `set -a; source server.env` のようにシェル経由で読み込む場合、値をクォートしていないと `$200000` や `$salt` がシェル変数として展開されてハッシュが破損しログインできなくなります。値は必ず **シングルクォート `'...'`** で囲んでください。

```sh
# 作成直後から他ユーザーに読まれないよう umask 077 を先に適用して作成する
(
  umask 077
  mkdir -p ~/.config/<app-name>
  cat <<'EOF' > ~/.config/<app-name>/server.env
<PREFIX>_AUTH_PASSWORD_HASH='pbkdf2_sha256$200000$<salt>$<hash>'
<PREFIX>_AUTH_TOKEN='<long-random-static-token>'
<PREFIX>_TOKEN_SECRET='<64-hex-secret-key>'
<PREFIX>_BASE_PATH='/<app-id>'
EOF
)
```

*(※ 既存ファイルを上書きする場合のみ、念のため権限を絞る `chmod 600 ~/.config/<app-name>/server.env` を併用してください。)*

### 6.2 常駐化パターン

#### macOS（`launchd` ユーザーエージェント例）

`~/Library/LaunchAgents/local.<app-name>.plist` に起動コマンド（環境ファイル読み込み＋サーバー起動）を定義しておくと、ログイン時にバックグラウンドで自動起動し、異常終了時も自動再起動されます。

> [!IMPORTANT]
> `launchd` 起動コマンド内で `set -a; source ~/.config/<app-name>/server.env` を実行するため、6.1 の通り `server.env` 内の値（特に `$` を含む PBKDF2 ハッシュ）を **必ずシングルクォート `'...'` で囲んで** ください（`systemd` の `EnvironmentFile=` と異なり、`source` は `$` をシェル変数として展開します）。

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>local.<app-name></string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>-lc</string>
    <string>set -a; source ~/.config/&lt;app-name&gt;/server.env; set +a; exec &lt;起動コマンド&gt;</string>
  </array>
  <key>WorkingDirectory</key>
  <string>/path/to/repository</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>/path/to/repository/log/server.out.log</string>
  <key>StandardErrorPath</key>
  <string>/path/to/repository/log/server.err.log</string>
</dict>
</plist>
```

#### Linux（`systemd --user` 例）

`~/.config/systemd/user/<app-name>.service` に `EnvironmentFile=%h/.config/<app-name>/server.env` と `ExecStart=` を記載し、`systemctl --user enable --now <app-name>` で常駐化できます（`systemd` の `EnvironmentFile=` は `$` 変数展開を行わないため、シングルクォート有無を問わずそのまま安全に読み込めます）。

---

## 7. トラブルシューティング（チェックリスト）

| 症状・エラー | 原因 | 対処 |
| :--- | :--- | :--- |
| `tailscale` コマンドが `The current bundleIdentifier is unknown to the registry` で落ちる | macOS 版バイナリをシンボリックリンクで直接起動した | 2.1 手順の `#!/bin/sh` + `exec` ラッパースクリプトへ置き換える |
| `systemextensionsctl list` が `[activated waiting for user]` のまま | macOS のセキュリティ承認が完了していない | **システム設定 → プライバシーとセキュリティ** の下部「セキュリティ」から Tailscale を「許可」する |
| サブパス `/<app-id>/` で開くと JS/CSS や `/api/` が 404 | ブラウザ末尾 `/` 欠如、またはフロントエンドが `/assets/...` 絶対パス固定 | サーバー側で `/<app-id>` → `/<app-id>/` リダイレクト、`base: "./"`、`<base href>` + ベースパス解決を使う |
| ポート指定時に `Address already in use` | Docker Desktop 等が `8080` 等を使用中 | `lsof -i :<port>` で衝突を確認し、`8090` など空きポートへ変更する |
| サーバー再起動のたびにブラウザで 401（再ログイン） | トークン署名鍵（`TOKEN_SECRET`）が未設定で起動ごとに再生成されている | 環境ファイルへ固定のランダム `TOKEN_SECRET` を保存する |
| `launchd` 常駐起動時に正しいパスワードでも 401 になる | `server.env` の PBKDF2 ハッシュをクォートせず、`source` 時に `$` が変数展開されている | `server.env` 内の値（特に `pbkdf2_sha256$...`）をシングルクォート `'...'` で囲む |
| ブラウザで `502 Bad Gateway`（Tailscale Serve URL アクセス時） | ホスト側のバックエンドプロセスが停止している／ポート不一致 | `tailscale serve status` の転送先ポートと実際に `lsof` で Listen しているポートを一致させる |

---

## 8. 実機確認・検証範囲

本手順書の記載内容のうち、検証済みの範囲とテンプレート記載（実機未検証）の範囲は次のとおりです。

| 対象 | 検証状況 | 内容 |
| :--- | :--- | :--- |
| 文書形式・リンク・Mermaid 構文 | CI / ローカル検証済み | `python3 .github/scripts/validate_docs.py docs/setup`（エラー 0 件・警告 0 件）、および Mermaid CLI 検証 |
| macOS / Android 導入・`tailscale serve --set-path` 疎通 | 実機確認済み | macOS arm64 でのスタンドアロン導入・Network Extension 許可・`exec` ラッパー・Node.js LTS 導入・Android 接続・`tailscale serve` HTTPS/SSE 疎通を確認 |
| `launchd` `.plist` / `server.env` (`umask 077`)・Linux (`systemd`) | テンプレート記載（実機未検証） | シェル展開・権限リスクを踏まえた推奨構成例。実環境適用時に起動ログおよびログイン動作を確認すること |

---

## 9. 作成完了チェック

- [x] `document_role`、`ssot_scope`、`status`、`owner` を Frontmatter へ設定した。
- [x] 特定の1プロジェクト・1言語に依存しない汎用設計・環境構築手順として整理した。
- [x] サブモジュール／アプリ本体／ホスト側ゲートウェイの責務境界を明記した。
- [x] 実際の秘密情報や固定個人パスを本文に含めていない。
- [x] 関連する環境ガイド・ガバナンス文書への相対リンクを設定した。

---

## 10. 改訂履歴 (Change Log)

| 版数 | 改訂日 | 変更者 | 変更内容・変更理由 (Why) |
| :--- | :--- | :--- | :--- |
| Rev.1.0 | 2026-11-29 | xzyozi | Tailscale 閉域 HTTPS（パス識別子公開）・Node/汎用 UI 連携・秘密情報/常駐管理の汎用セットアップ手順書を新規作成 |
| Rev.1.1 | 2026-12-01 | xzyozi | レビュー指摘に基づき `server.env` 作成時の `umask 077` 事前適用、PBKDF2 ハッシュのシングルクォート必須注記、`launchd`/`systemd` の挙動差、および実機確認範囲を追記 |
