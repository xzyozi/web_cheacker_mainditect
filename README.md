# 🕵️ Web更新チェッカー (Quick/Fullスキャン対応)

## 📌 概要

このツールは、Webページの更新を定期的にチェックするためのPythonスクリプトです。Playwrightを使用してDOM構造を取得し、主要なコンテンツの差分を比較して、変更が検出された場合に通知や記録を行います。

## ✨ 主な機能

- **デュアルスキャンモード:**
    - **Fullスキャン:** DOM構造全体を解析し、主要なコンテンツのセレクタを特定・抽出します。初回スキャンやQuickスキャンが失敗した際に使用されます。
    - **Quickスキャン:** 前回特定されたCSSセレクタを使用して、コンテンツの変更を迅速に確認します。非常に高速ですが、DOM構造の変更に影響を受けやすいです。
- **メール通知:** ページの更新が検出されると、スクリーンショット付きの通知メールを送信します。
- **ユーザーごとの設定:** 複数のユーザープロファイルをサポートしており、それぞれが独自のURLリストと設定を持つことができます。
- **堅牢なエラーハンドリング:** スクリーンショットやネットワークの失敗に対して堅牢に設計されており、アプリケーションの継続的な実行を保証します。
- **詳細なロギング:** すべての操作、エラー、スキャン結果の詳細なログを記録します。

## 📁 ディレクトリ構成

```
main/
│
├─ config/                 # 設定の一元定義 (config_schema.json: 項目・既定値・範囲・選択肢)
├─ users/                  # ユーザーごとの設定とデータ
│   ├─ config.yaml         # 共通のメインアプリケーション設定 (DB にプロファイルの設定が無い節で使用)
│   ├─ sample/             # 新規プロファイル作成用のサンプルテンプレート
│   │   ├─ cheacker_url.json.sample
│   │   └─ mail.yaml.sample
│   └─ {ユーザー名}/        # ユーザーディレクトリ (Git管理対象外、例: 'jav')
│       ├─ cheacker_url.json  # 旧版の監視対象URLのリスト (JSON配列)。最初の1回だけ SQLite へ取り込み、取り込んだら名前に .imported が付く
│       ├─ config.yaml        # 旧版のこのユーザー用の設定 (任意)。最初の1回だけ SQLite へ取り込み、取り込んだら名前に .imported が付く
│       ├─ mail.yaml          # メール通知設定
│       └─ data/
│           └─ images/        # スクリーンショットの永続的な保存場所
│
├─ src/                    # アプリケーションのソースコード（実行時は src を PYTHONPATH 先頭に置いて起動）
│   ├─ web-cheackerV3.py   # アプリケーションを実行するためのメインスクリプト
│   ├─ content_extractor/  # コンテンツ抽出とスキャンのためのコアロジック
│   ├─ search_quality/     # 検索結果ページの品質評価（任意機能。監視本流からは未使用）
│   ├─ mail/               # メール送信モジュール
│   ├─ text_struct/        # メール用のHTML生成ロジック
│   └─ utils/              # 共通ユーティリティ (setup_logger.py / util_str.py / file_handler.py)
├─ data/                   # Fullスキャン結果などの確認・デバッグ用出力 (Git管理対象外)
│   └─ {ドメイン}.json     # Fullスキャン成功時の抽出結果DOMツリーJSON（ドメインごとに上書き）
│
├─ log/                    # 実行ログ
│   └─ web-chk_YYYYMMDD_HHMMSS.log
│
├─ test/                   # テスト（pytest）
├─ pyproject.toml          # プロジェクト設定および依存関係の定義
├─ uv.lock                 # uv による依存関係ロックファイル
└─ README.md               # このファイル
```

## ⚙️ 要件

このプロジェクトには Python 3.10 以上が必要です。依存関係は `pyproject.toml` と `uv.lock` で管理されており、[`uv`](https://docs.astral.sh/uv/) によるインストールを推奨しています（詳細手順は [docs/setup/python_setup.md](./docs/setup/python_setup.md) を参照）。

**主な依存関係:**
- `pandas`
- `PyYAML`
- `playwright`
- `Pillow`
- `aiohttp`
- `jinja2`

検索結果ページの品質評価（`search_quality` パッケージの `evaluate_search_quality`、`search_quality/search_and_validate.py`）を使う場合は、追加の依存関係（`scikit-learn`、`sentence-transformers`）が必要です。これらは容量が大きいため、通常のインストールには含まれません。

```bash
uv sync --extra quality
# 開発用ツールも含める場合
uv sync --extra dev --extra quality
# pip を利用する場合
pip install ".[quality]"
```

## 🛠️ インストールとセットアップ

1.  **Pythonの依存関係をインストール（`uv` 推奨）:**
    ```bash
    # アプリケーション実行用の依存関係を同期（.venv が自動作成されます）
    uv sync

    # テスト・Lint・型チェック等の開発用ツールも含める場合
    uv sync --extra dev
    ```
    *(従来の `pip` 環境を使う場合は、仮想環境を作成・有効化したうえで `pip install .` または `pip install -r requirements.txt` を実行してください。)*

2.  **Playwrightブラウザをインストール:**
    ```bash
    uv run playwright install
    ```

3.  **ユーザープロファイルの設定:**
    - `users/`ディレクトリ内に新しいディレクトリを作成します (例: `users/my_profile`)。実プロファイルは `.gitignore` により Git 管理対象外になります。
    - 共通設定として `users/config.yaml` を利用できます。プロファイルごとの設定は DB（`data/web_cheacker.db`）が持ち、Web 管理画面の設定画面から節ごとに変更します。
    - `users/sample/` 内の `.sample` ファイルを新しいユーザーディレクトリへコピーし、`.sample` を外して実設定に書き換えます（メール通知を有効にする場合は `mail.yaml.sample` → `mail.yaml` も設定します）。

    **a) 監視対象URL（SQLite）**
    監視対象URLとその状態は、`data/web_cheacker.db`（SQLite）が持ちます。URLの追加・削除は Web 管理画面から行います（スキャンの CLI も同じ DB を使うため、Web API が動いていなくてもスキャンできます）。
    旧版の `users/{ユーザー名}/cheacker_url.json` がある場合は、そのプロファイルを最初に使ったときに、一度だけ DB へ取り込みます。取り込んだファイルは `cheacker_url.json.imported` に名前が変わり、以後は読み書きしません（このファイルを編集しても反映されません）。ファイルが壊れていて読めない場合は、直すか削除するまで、そのプロファイルはスキャンできません（終了コード 81）。以下は、取り込み元のファイルの形式です。JSONオブジェクトの配列で、新しいURLは `url` のみで足ります。
    ```json
    [
      {"url": "https://example.com/news", "run_code": "", "result_vl": "", "updated_datetime": "", "full_scan_datetime": "", "css_selector_list": [], "web_page_type": ""},
      {"url": "https://another-site.org/updates", "run_code": "", "result_vl": "", "updated_datetime": "", "full_scan_datetime": "", "css_selector_list": [], "web_page_type": ""}
    ]
    ```

    **b) `config.yaml`（任意）**
    このファイルはアプリケーションの動作を制御します。設定は節（`scan`、`notification`、`screenshot`）ごとに、DB のプロファイルの設定、共通の `users/config.yaml`、既定の動作、の順に選ばれます。共通の `users/config.yaml` は毎回読むため、書き換えるとすぐに反映されます。項目の既定値・範囲・選択肢は `config/config_schema.json` にあります。

    旧版の `users/{ユーザー名}/config.yaml` がある場合は、そのプロファイルを最初に使ったとき（スキャン、Web 管理画面、移行コマンド）に、一度だけ DB へ取り込みます。取り込んでも効いている値は変わりません（ファイルにない節は既定値で作ります）。取り込んだファイルは `config.yaml.imported` に名前が変わります。**以後は DB が正本で、ファイルを書き換えても反映されません**（Web API なしで設定を変える管理用 CLI は、ADR-004 の D-7 で追加する予定です）。ファイルが壊れていて読めない場合は、直すか削除するまで、そのプロファイルはスキャンできません（終了コード 81）。以下は、ファイルの形式です。
    ```yaml
    scan:
      worker_threads: 2       # 並列スキャン数
      timeout_per_url: 60     # 各URLの処理時間監視の閾値秒数（超過時はログ・エラー記録のみ、途中中断なし）

    notification:
      type: 'email'           # 'email' または 'none'。'none' の場合 mail.yaml は不要
      notify_on_error: true   # エラー発生時にメールを送信する

    screenshot:
      enabled: true           # 差分URLのスクリーンショットを有効にする（notification.type に関わらず有効。永続画像は users/{ユーザー名}/data/images/ へ保存。メール用一時画像は実行ごとに OS 一時ディレクトリを使用）
      email_width: 500        # メール内のスクリーンショットの幅
      permanent_width: 1920   # 保存用スクリーンショットの幅
    ```

    **c) `mail.yaml`**
    メール通知を有効にする場合にだけ作成します。`notification.type` が `none` の場合、このファイルは不要です。通知を送信するためのメールアカウント認証情報を設定します。
    ```yaml
    gmail:
      receiver_mail: 'recipient@example.com'
      account: 'your_sender_email@gmail.com'
      password: 'your_gmail_app_password'
    ```
    *(注意: Gmailで2段階認証が有効になっている場合は、「アプリパスワード」を使用する必要があります。)*


## ▶️ 実行方法

`src/` への `PYTHONPATH` 設定や仮想環境・環境ファイルの読み込みを自動で行う起動スクリプトを用意しています（ルート直下の `.env` や、`~/.config/web-cheacker/server.env` / `%USERPROFILE%\.config\web-cheacker\server.env` があれば自動で読み込みます）。

* **Web API 認証用パスワードハッシュ・署名鍵の生成:**
  ```bash
  # macOS / Linux
  ./scripts/gen_hash.sh
  ```
  ```bat
  rem Windows (cmd.exe / PowerShell)
  scripts\gen_hash.bat
  ```
* **DB スキーマ移行（初回やアップグレード時）:**
  ```bash
  # macOS / Linux
  ./scripts/migrate_db.sh --dry-run
  ./scripts/migrate_db.sh
  ```
  ```bat
  rem Windows (cmd.exe / PowerShell)
  scripts\migrate_db.bat --dry-run
  scripts\migrate_db.bat
  ```
* **Web API ＋ 管理画面サーバー:**
  ```bash
  # macOS / Linux（WCM_AUTH_PASSWORD_HASH / WCM_AUTH_PASSWORD / WCM_AUTH_TOKEN のいずれかが必須）
  ./scripts/start_web.sh --host 127.0.0.1 --port 8090 --base-path /web-checker
  ```
  ```bat
  rem Windows (cmd.exe / PowerShell)
  scripts\start_web.bat --host 127.0.0.1 --port 8090 --base-path /web-checker
  ```
* **スキャン単体実行（ユーザープロファイル名省略時は `jav`）:**
  ```bash
  # macOS / Linux
  ./scripts/run_scan.sh my_profile
  ```
  ```bat
  rem Windows (cmd.exe / PowerShell)
  scripts\run_scan.bat my_profile
  ```

直接 Python で起動する場合は、プロジェクトのルートで実行してください（`users/`、`log/`、`data/` はカレントディレクトリ基準で解決されます）。

```bash
python src/web-cheackerV3.py my_profile
```

### OS のタスクからの定期実行・終了コード・ジョブの取り消し

* **OS のタスク（Windows のタスクスケジューラなど）から起動するとき:**
  * `scripts\run_scan.bat my_profile`（macOS / Linux は `./scripts/run_scan.sh my_profile`）を指定します。作業フォルダーはスクリプトがリポジトリの直下へ移します。`python src/web-cheackerV3.py` を直接指定する場合は、タスクの作業フォルダーをリポジトリの直下にしてください。
  * `cheack.bat` は最後に `pause` があり、入力待ちで止まるため、タスクには使わないでください。
  * プロファイル名は引数で渡します（省略すると `jav`）。
* **同じプロファイルは重ねて実行されません:** 直接起動したスキャンも、Web 管理画面から起動したスキャンと同じく、実行中のジョブとして記録されます。同じプロファイルのスキャンがすでに実行中なら、あとから起動した側は何もせずに終了コード 82 で終わります。タスクの間隔は、スキャンにかかる時間より長くしてください。スキャンが 180 秒以上、生きていることを示す時刻を更新しなくなると、止まったものとみなされ、次の起動で引き継がれます。
* **終了コード**（OS のタスクの記録で原因を見分けられます）:

  | 終了コード | 意味                                                                                                           |
  | :--------- | :------------------------------------------------------------------------------------------------------------- |
  | 0          | 成功                                                                                                           |
  | 78         | DB のスキーマの版が古い。`scripts/migrate_db` を実行する                                                       |
  | 79         | DB が、このコードでは開けない（互換の印がコードの版を上回る、または互換の印がない）                            |
  | 81         | 取り込み元の `cheacker_url.json` または `config.yaml` が読めない。直すか、不要なら消す                         |
  | 82         | 同じプロファイルのスキャンがすでに実行中（実行中のジョブの ID を表示する）                                     |
  | 83         | ジョブを失った（取り消された、または時間切れ）。結果は保存せず、メールも送らない                               |

* **実行中のジョブの取り消し:** Web API の `POST /api/scans/{ジョブID}/cancel` を、ログインで得たトークン付きで呼びます（画面からの取り消しは、今後追加します）。ジョブ ID は、ジョブの一覧（`GET /api/profiles/{プロファイル名}/scans`）で確かめます。取り消しは記録を更新するだけで、スキャンのプロセスは、次の時刻の更新（最大30秒後）で気づき、結果を保存せずに終了コード 83 で終わります。
  ```bash
  curl -X POST -H "Authorization: Bearer <トークン>" http://127.0.0.1:8090/web-checker/api/scans/<ジョブID>/cancel
  ```

### 品質評価（任意機能）

`src` を `PYTHONPATH` に加えて、プロジェクトのルートから実行します。

```powershell
$env:PYTHONPATH = "src"
uv run python -m search_quality.evaluate <URL> --query <検索クエリ>
```

## 🧪 テストとカバレッジ

```bash
uv sync --extra dev
uv run pytest --cov --cov-report=term-missing
```

カバレッジの対象は `src/` 配下です（設定は `pyproject.toml` の `[tool.coverage.*]`）。
