---
title: "詳細設計書"
document_type: "detailed_design"
document_number: "WCM-DD-001"
document_role: "normative"
ssot_scope: "module_behavior"
status: "draft"
version: "0.18"
created_at: "2026-11-24"
updated_at: "2026-12-07"
author: "xzyozi"
owner: "xzyozi"
purpose: "Web更新チェッカーの各モジュールの制御フロー、関数契約、DTO、状態遷移、エラー処理、機能テスト要件を、現行実装から逆起こしして定義するため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../README.md）"
  - "WCM-BD-001 基本設計書正本（相対パス: ./WCM-BD-001_基本設計書.md）"
  - "WCM-DS-001 データ構造仕様書正本（相対パス: ./WCM-DS-001_データ構造仕様書.md）"
  - "ADR-002 例外処理方針とRuff BLE/B適用基準（相対パス: ../adr/ADR-002_exception-handling-policy.md）"
  - "ADR-003 Web管理画面の閉域公開方式・control-sync-ui連携・SQLite部分移行。ADR-004 で置換（相対パス: ../adr/ADR-003_web-ui-control-sync-and-sqlite.md）"
  - "ADR-004 管理画面の業務データの正本と変更の配信、閉域公開の認証（相対パス: ../adr/ADR-004_web-ui-data-ownership-and-change-notification.md）"
  - "ADR-005 DB スキーマの移行と、前の版との互換の決まり（相対パス: ../adr/ADR-005_db-schema-migration-and-compatibility.md）"
  - "content_extractor モジュール 詳細テスト設計書（相対パス: ../test/test_design_content_extractor.md）"
---

# 詳細設計書（Web更新チェッカー モジュール挙動・関数契約・DTO）
**スキャン方針決定、メインコンテンツ検出、更新検知、通知、Web API・管理UI・SQLite連携の制御仕様**

---

## 1. 概要

### 1.1 本書の目的と範囲

WCM-BD-001 で定義した構成要素（C-001〜C-012）の内部制御を定義する。永続化される形式（`data/web_cheacker.db` など）は WCM-DS-001 を正本とし、本書では参照だけを行う。

### 1.2 本書のSSOT範囲と文書境界

- **本書の正本範囲**: `module_behavior`。制御フロー、関数契約、DTO、状態遷移、エラー・再試行を定義する。
- **基本設計との境界**: 全体方針・責務・依存方向・閉域公開境界は WCM-BD-001 を正本とする。
- **データ構造との境界**: 保存形式、SQLite スキーマ、旧ファイルの取り込み規則、原子書き込みは WCM-DS-001 を正本とする。
- **外部公開**: 第三者システム向けの外部公開機能は無い。Web 管理画面向けの HTTP API（`/api/*`）は Tailscale 閉域網内で利用する運用者専用インターフェースとして、独立した IF 仕様書は作成せず本書（3.11〜3.12）で認証・エンドポイント契約を定義する。外部システム（Webサイト、SMTP、Google検索）との接続契約は 3.4〜3.9 の各節に記載する。
- **テスト**: 本書は機能テスト要件（TR-xxx）のみ定義する。テストケースと結果は [テスト設計書](../test/test_design_content_extractor.md) と今後作成するテスト計画・結果報告書を正本とする。

### 1.3 対象機能一覧

| 機能ID | 機能名                                                     | 実装                                                                                                                              | 公開範囲         | 節   |
| :----- | :--------------------------------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------- | :--------------- | :--- |
| F-001  | 実行制御（バッチ全体）                                     | `src/web-cheackerV3.py` `main`                                                                                                    | 内部             | 3.1  |
| F-002  | ユーザー設定の読込                                         | `User`                                                                                                                            | 内部             | 3.2  |
| F-003  | URL状態の管理と保存                                        | `DataManager`                                                                                                                     | 内部             | 3.2  |
| F-004  | スキャン方針決定（URL単位）                                | `process_url_async`                                                                                                               | 内部             | 3.3  |
| F-005  | Fullスキャン                                               | `extract_main_content`                                                                                                            | 内部             | 3.4  |
| F-006  | Quickスキャン                                              | `quick_extract_content`                                                                                                           | 内部             | 3.5  |
| F-007  | メインコンテンツのスコアリング                             | `MainContentScorer`、`rescore_main_content_with_children`                                                                         | 内部             | 3.6  |
| F-008  | ページ種別判定と最新ページ追従                             | `WebTypeCHK`、`PageMonitor`                                                                                                       | 内部             | 3.7  |
| F-009  | ページ準備・robots.txt・スクリーンショット                 | `playwright_helpers.py`                                                                                                           | 内部             | 3.7  |
| F-010  | 検索結果ページの品質評価                                   | `search_quality.evaluate`、`RelevanceScorer`                                                                                      | 内部（単体実行） | 3.8  |
| F-011  | 検索妥当性検証                                             | `search_quality/search_and_validate.py`                                                                                           | 内部（単体実行） | 3.8  |
| F-012  | 通知（更新・エラー）                                       | `NotificationManager`、`send_email`、`generate_html`                                                                              | 内部             | 3.9  |
| F-013  | 横断基盤（ログ・パス作成・JSON保存）                       | `utils.setup_logger`、`utils.util_str`、`utils.file_handler`                                                                      | 内部             | 3.10 |
| F-014  | SQLite状態・ジョブ永続化、旧URLファイルの取り込み、スキーマの版管理と移行 | `src/storage/sqlite_store.py` (`SQLiteStateStore`, `atomic_write_text`)、`src/storage/migration.py`、`src/storage/migrate_cli.py` | 内部             | 3.11 |
| F-015  | Web API認証・署名トークン管理                              | `src/web_api/auth.py` (`AuthConfig`, `hash_password`)                                                                             | 内部             | 3.11 |
| F-016  | Web APIサーバー・ジョブ実行・SPA配信                       | `src/web_api/server.py` (`create_app`, `_auth_middleware`, `_LoginRateLimiter`)                                                   | 閉域管理UI向け   | 3.12 |
| F-017  | Web管理フロントエンド・状態同期                            | `web/packages/ops-ui-kit`、`web/apps/web-cheacker`                                                                                | 閉域管理UI       | 3.13 |
| F-018  | 管理用 CLI（URL・設定・ジョブ・移行・書き出しと取り込み直し） | `src/storage/admin_cli.py`（`main`）、`scripts/admin.sh`、`scripts/admin.bat` | 運用者の CLI | 3.14 |

### 1.4 ADR-004/005 による変更予定（未実装）

[ADR-004](../adr/ADR-004_web-ui-data-ownership-and-change-notification.md) と [ADR-005](../adr/ADR-005_db-schema-migration-and-compatibility.md) の決定のうち、本書の範囲に当たる変更を示す。2章以降は現行実装のままとし、各作業の実装と同時に該当する節を書き換えて、本節の行を消す。作業の番号（D-1〜D-8）は WCM-BD-001 §1.4 で定義する。間隔や時間切れなどの具体的な値は、各作業で実装とあわせて決める。

ADR-004 2.2（認証なしの起動を認めない）は実装済みであり、3.12 と TR-031 に反映済みである。D-1（スキーマの版管理・互換の印・移行）も実装済みであり、3.11、3.12、6章、TR-036、TR-037 に反映した。D-2〜D-6 がスキーマを変えるときは、`MIGRATIONS` に版を1つ足し、WCM-DS-001 §11.4 に確認結果を書く。 D-2（監視 URL の正本の一本化、#115）も実装済みであり、3.1、3.2、3.11、3.12、6章、TR-038 に反映した。D-3（設定の SQLite 化）も実装済みであり、3.1、3.2、3.11、3.12、4.2、4.3、6章、TR-001、TR-039〜TR-042 に反映した。D-4 が使う DB 全体で1つの通し番号は、D-3 で足した。D-5（スキャンのジョブ管理）も実装済みであり、3.1、3.2、3.11、3.12、4.3、5、6、7章（TR-029、TR-043〜TR-048）に反映した。取り消しは、失敗（`failed`）と区別する終了状態 `cancelled` にし、画面にも取り消しの操作を足した（取り消しの API までを D-5 で実装し、状態の分離と画面の操作はその次の変更で足した）。D-7（管理用 CLI）も実装済みであり、1.3（F-018）、3.1（終了コード 84〜87）、3.11、3.14、6、7章（TR-049〜TR-056）に反映した。

| 作業 | 本書で書き換える節           | 変更の内容                                                                                                                                                                                                                                                                                                                                                                                                                                         | 正本                     |
| :--- | :--------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :----------------------- |
| D-4  | 3.12、3.13、4.3、7           | SSE の通知の口を足す。REST と同じ `Authorization` ヘッダーで認証し、接続直後にすべての版番号と正本サーバーの起動 ID、以後は変わった版番号を送る。ping を送り、トークンの期限で接続を閉じる。REST の応答に、データと同じ読み取りのトランザクションで読んだ版番号を付ける。画面は版番号を比べて種類ごとに取り直し、起動 ID が変われば全部を取り直す。2秒ごとのジョブの取り直しをやめ、保存していない設定の節は上書きせずに知らせる                   | ADR-004 2.5              |
| D-6  | 1.3、3.11、3.12、3.13、7     | `relay_*` メソッド、`/api/relay-store/*`、`/relay` の中継、`?token=` による認証の例外、`/api/health` の `relay_enabled`、`create_app` の `relay_upstream_url` と `WCM_RELAY_UPSTREAM_URL`、`@wcm/relay-server`、`useControlSync`、`SyncStatusPill`、`@csu/*` への依存を削除する。ヘッダーの状態表示は D-4 の接続状態の部品に置き換える                                                                                                             | ADR-004 2.3              |

---

## 2. 共通方針

### 2.1 例外処理

[ADR-002](../adr/ADR-002_exception-handling-policy.md) に従う。

| 区分                     | 方針                                                                                                     | 該当箇所                                        |
| :----------------------- | :------------------------------------------------------------------------------------------------------- | :---------------------------------------------- |
| 内部モジュール           | 想定される具体例外（Playwright、aiohttp、OS）だけ捕捉し、`None` を返す。想定外の例外は記録して再送出する | `content_extractor/` 全般                       |
| フォールバック可能な処理 | 具体例外を記録して継続する                                                                               | セレクタ試行、ページ解放、日時解析              |
| 最上位バッチ境界         | `Exception` を捕捉し、スタックトレースを記録し、エラー一覧へ追加して次のURLへ進む                        | `process_url_async`、`search_and_validate.main` |

### 2.2 スキャンの2モードと最新ページ追従

- **Fullスキャン**: DOM全体を取得して本文領域を特定し、セレクタ候補を保存する。
- **Quickスキャン**: 保存済みセレクタで本文領域だけを取得する。
- いずれも結果は DTO `DOMTreeSt`（4章）で返す。

### 2.3 時刻

- 内部の保存時刻は UTC の ISO 8601（末尾 `Z`）とする。解析は ISO 8601 を先に試し、失敗した場合は旧形式（`YYYYMMDD HH:MM:SS` など10種）を UTC として解釈する。タイムゾーンを持たない ISO 形式（例: `2024-01-02 03:04:05`）も UTC として扱う。いずれも解析できない場合は `1970-01-01T00:00:00Z` を用いて警告する。
- Fullスキャンの要否は、`full_scan_datetime` と現在時刻の差を「日数（切り捨て）」で比較する。空欄または解析不能の場合は99日とみなす。

---

## 3. モジュール別詳細

### 3.1 実行制御（F-001）

**契約**: `main()` はコマンド引数の第1引数をユーザー名とする（省略時 `jav`）。戻り値は無い。

```mermaid
sequenceDiagram
    participant U as 運用者
    participant M as main
    participant US as User
    participant DM as DataManager
    participant B as Chromium
    participant W as process_url_async
    participant N as NotificationManager
    participant J as scan_jobs（SQLite）
    participant H as 時刻の更新（別スレッド）

    U->>M: 起動（ユーザー名）
    M->>M: SQLiteStateStore を開き、config.yaml を一度だけ取り込む（読めなければ終了コード 81）
    M->>US: 設定を節ごとに解決（SQLite と users/config.yaml）
    alt notification.type=email
        M->>US: mail.yaml を読込（必須）
    end
    M->>M: 旧 cheacker_url.json を一度だけ取り込む（読めなければ終了コード 81）
    M->>J: ジョブを確保（WCM_JOB_ID があれば引き継ぐ、なければ cli として登録。すでに実行中なら終了コード 82、引き継げなければ 83）
    M->>H: 生きていることを示す時刻の更新を開始（30 秒ごと）
    M->>M: 一時フォルダ作成
    M->>DM: URL状態を読込
    M->>B: 起動（1回）
    loop 各URL（セマフォで同時実行数を制限）
        M->>W: タスク作成
        W->>B: Quick または Full
        W->>DM: 結果反映 / 失敗時クリア
    end
    M->>DM: save_data（スキャン結果を先に保存）
    M->>DM: chk_diff（差分URL）
    alt 差分あり かつ screenshot.enabled
        M->>B: 撮影（メール用 / 永続用）
    end
    M->>B: 終了
    M->>DM: 画像ファイル名を反映し save_data
    M->>J: メールの直前に running を確認（running でなければ送らず終了コード 83）
    M->>N: 更新通知
    M->>J: エラー通知の直前に running を確認
    M->>N: エラー通知
    M->>M: 一時フォルダ削除（finally）
    M->>H: 更新を止める（finally）
    M->>J: ジョブを終える（succeeded / failed。すでに終わっていれば何もしない）
```

| 手順 | 内容                                                                                                                                                  | 失敗時                                                    |
| :--- | :---------------------------------------------------------------------------------------------------------------------------------------------------- | :-------------------------------------------------------- |
| 1    | `SQLiteStateStore`（環境変数 `WCM_DB_PATH`、無ければ `data/web_cheacker.db`）を開き（スキーマの版が古ければ終了コード 78）、プロファイルの `config.yaml` を一度だけ取り込む（読めなければ終了コード 81）。続けて `User` を生成する。`users/` 配下のディレクトリと必要ファイルを自動作成し、設定を節ごとに解決する（3.2）。`notification.type=email` の場合のみ `mail.yaml` を読み込む | メール通知有効時に `mail.yaml` が無い場合は例外で終了する |
| 2    | 旧 `cheacker_url.json` を一度だけ取り込み（読めなければ終了コード 81）、ジョブを確保する。環境変数 `WCM_JOB_ID` があれば `adopt_job` で引き継ぎ（引き継げなければ `JobNotOwnedError`、終了コード 83）、なければ `try_create_running_job(profile, "cli")` で登録する（すでに実行中なら `ScanAlreadyRunningError`、実行中のジョブの ID を表示して終了コード 82）。続けて、生きていることを示す時刻を `touch_job` で30秒ごとに更新するデーモンスレッド（`JobHeartbeat`）を始める | 終了コード 81、82、83 で終了する |
| 3    | `tempfile.mkdtemp(prefix="wcm_temp_")` で実行ごとに隔離された一時ディレクトリを生成する（設定値 `screenshot.temporary_dir` は参照・削除しない）。`DataManager`（自分のジョブの ID を持つ）を生成して、各行の URL が空でないものにタスクを作る | - |
| 4    | `scan.worker_threads`（既定2）個のセマフォで同時実行数を制限し、`asyncio.gather` で全完了を待つ                                                       | 個別失敗は 3.3 で隔離済み                                 |
| 5    | `save_data` で保存し、`chk_diff` で差分URLを得る。保存は自分のジョブの ID を付けて行い、ジョブが `running` でなければ何も書かずに `JobLostError`（終了コード 83）になる | ジョブを失っていれば、保存・撮影・通知をせずに終了する |
| 6    | 差分があり `screenshot.enabled` が真なら、メール用（`email_width`、既定500）と永続用（`permanent_width`、既定1920）の2回撮影する                      | 個別URLの失敗は `None` で返り、処理は続く                 |
| 7    | ブラウザを閉じ、永続画像のファイル名を `image_filename` に反映して再保存する                                                                          | -                                                         |
| 8    | 更新通知、エラーログ出力、エラー通知を行う。メールを送る直前（更新通知とエラー通知のそれぞれ）に、`is_job_running` でジョブが `running` か確かめ、そうでなければ送らずに `JobLostError`（終了コード 83）で終わる | 通知送信の例外は伝播する（データは保存済み） |
| 9    | `finally` で一時フォルダを再度削除する                                                                                                                | -                                                         |
| 10   | `finally` で、時刻の更新のスレッドを止め、ジョブを終える。成功は `succeeded`（`exit_code` 0、`summary` に `url_count`＝URL の一覧の件数。件数は CLI が数える）、例外は `failed`（`exit_code` 1、`error_message` に例外の種類）、`KeyboardInterrupt`・取り消しなどの中断は `failed`（`Scan interrupted.`）。条件付きの更新（`finish_job_if_running`）なので、すでに終わったジョブ（取り消し・時間切れ）は上書きせず、エラーにもしない | ジョブの記録の失敗は、元の例外と終了コードを隠さない（ログのみ） |

注: 撮影の有効可否は `notification.type` を確認しない。永続画像の保存先は設定値ではなく `users/<名前>/data/images` 固定である。

**ジョブの持ち主（ADR-004 2.6）**: ジョブはスキャンの CLI が持つ。

- **生きていることを示す時刻**: `JobHeartbeat` は、イベントループとは別のデーモンスレッドで、`JOB_HEARTBEAT_INTERVAL_SECONDS`（既定30秒）ごとに `touch_job` を呼ぶ。処理が詰まっても更新が遅れない。DB が一時的に使えない（例外）だけでは、ジョブを失ったとはみなさず、次の周期で再試行する。
- **ジョブを失ったとき**: `touch_job` が False を返したら、`lost` を立て、`loop.call_soon_threadsafe` でメインのタスクを取り消す。`main` は、取り消しを `JobLostError` に置き換え、スキャン結果の保存とメールの送信をせずに、終了コード 83 で終わる。取り消してから `JOB_LOST_EXIT_GRACE_SECONDS`（既定30秒）たってもプロセスが終わらないときは、`os._exit(83)` で強制的に終える（最後の手段。定数はテストで差し替える）。
- **終了コード**: 定数は `src/storage/exit_codes.py` の1か所に置く。

| 終了コード | 意味                                                                                       |
| :--------- | :----------------------------------------------------------------------------------------- |
| 78         | DB のスキーマの版が古い（移行のコマンドを案内する）                                        |
| 79         | DB が互換でない・互換の印がない                                                            |
| 80         | 移行のコマンドが、運用者の確認が必要な状態（未終了のジョブ）で止めた                       |
| 81         | 取り込み元の `cheacker_url.json` または `config.yaml` を読めない                           |
| 82         | 同じプロファイルのスキャンがすでに実行中（実行中のジョブの ID を表示する）                 |
| 83         | ジョブを失った（取り消し・時間切れ）、または `WCM_JOB_ID` のジョブを引き継げなかった       |

84〜87 は、スキャンの CLI ではなく、管理用 CLI（3.14）が使う。

| 終了コード | 意味（管理用 CLI） |
| :--------- | :----------------- |
| 84 | 入力が検査に合わない（プロファイル名、URL、設定の節・項目・値、`節.項目=値` の形式） |
| 85 | 対象が見つからない（プロファイルのディレクトリ、URL、ジョブ、取り込むファイル）、またはジョブがすでに終わっている |
| 86 | 状態のため断った（URL の重複、取り込んでいないファイルが残っている、書き出し先に同名のファイルがある） |
| 87 | 確認のプロンプトで承認されなかった（何も変更していない） |

### 3.2 設定と状態管理（F-002、F-003）

#### User

| 項目       | 内容                                                                                                                                          |
| :--------- | :-------------------------------------------------------------------------------------------------------------------------------------------- |
| 入力       | ユーザーディレクトリ名                                                                                                                        |
| 副作用     | `users/`、`json/`、`data/images` を無ければ作成する（`cheacker_url.json` は作らない）                                                         |
| 設定の解決 | `load_app_config(store)`。`SQLiteStateStore.get_profile_config` で、節ごとに、プロファイルの行の値（NULL でなければ）、共通の `users/config.yaml`（毎回読む。読めなければ警告して無いものとする）、空、の順に選ぶ。`self.config` は今までと同じ「節 → 項目」の辞書で、出どころが `default` の節を含まない（使う側が既定値を使う）。どの節も `default` なら警告する。`User(directory, store=None)` は、`store` が無ければ `WCM_DB_PATH`（無ければ `data/web_cheacker.db`）を開く |
| 通知送信   | `mail.yaml` の `gmail.receiver_mail` 宛に `send_email` を呼ぶ。`mail.yaml` が空（None）の場合は送信せず警告する                               |

#### 設定の一元定義と検査（`src/storage/app_config.py`、`config/config_schema.json`）

正本サーバーとスキャンの CLI（`SQLiteStateStore` 経由）が共有する。項目・既定値・範囲・選択肢は WCM-DS-001 §6 を正本とする。

| 関数 | 契約 |
| :--- | :--- |
| `load_schema()` | `config/config_schema.json` を読み（1回だけ）、`{節: {項目: ItemSpec(type, default, min, max, choices)}}` を返す。既定値が自分の定義に合わなければ `ValueError` |
| `allowed_sections()` | 許可する節（`scan`、`notification`、`screenshot`）。`web_api.server._ALLOWED_CONFIG_SECTIONS` もこれを使う |
| `default_section(section)` | 節のすべての項目を既定値で埋めた辞書（取り込みで、ファイルにない節に使う） |
| `section_errors(section, value)` / `validate_section(section, value)` | 型（整数は真偽値を含まない、数値は有限）、範囲（両端を含む）、選択肢を検査する。項目の欠けは許し、一元定義にない項目（廃止した項目を含む）は誤りとする。`validate_section` は、誤りがあれば `ConfigValidationError(errors)` |
| `clean_imported_section(section, value)` | 取り込み用。廃止した項目と一元定義にない項目を捨てて警告にし、型・範囲・選択肢に合わない値は警告だけで残す |
| `strip_removed_items(section, value)` | 廃止した項目（`screenshot.temporary_dir`、`screenshot.permanent_dir`）を取り除く（互換の PUT 用） |
| `validate_profile_name(profile)` / `is_valid_profile_name(profile)` | `[A-Za-z0-9_-]{1,64}` で、予約名 `sample` でないこと。不正なら `InvalidProfileError`。`web_api.server._validate_profile_name` と、`SQLiteStateStore` の設定のメソッドが使う |

#### DataManager

| 操作                         | 契約                                                                                                                                                                                                                                                                                                                                               |
| :--------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 生成 | `DataManager(store, profile, job_id=None)`。`job_id` は、スキャンの CLI が持つジョブの ID（保存で使う）。`SQLiteStateStore.list_urls(profile)` で自分のプロファイルの URL を読み、`id`、`url`、`run_code`、`result_vl`、`updated_datetime`、`full_scan_datetime`、`css_selector_list`、`web_page_type`、`image_filename` の列を持つ表にする。URL が0件でも、これらの列を持つ空の表で開始する。null は空文字、`css_selector_list` がリストでなければ空リストにする。読み込み直後の複製を `before_df`（差分の比較用）と、前回の保存時の状態（変更行の判定用）に保持する |
| `get_record_as_dict`         | 行を辞書で返す                                                                                                                                                                                                                                                                                                                                     |
| `update_scan_result`         | `result_vl`（`links` のSHA-256）、`updated_datetime`、`css_selector_list`、`web_page_type` を更新し、URLが変わっていれば URL も更新する                                                                                                                                                                                                            |
| `update_scan_metadata`       | ハッシュ未変化時に、`css_selector_list`、`web_page_type`、および変更された場合の URL のみを更新する（`result_vl` と `updated_datetime` は保持する）                                                                                                                                                                                                |
| `update_full_scan_timestamp` | `full_scan_datetime` のみ現在時刻にする                                                                                                                                                                                                                                                                                                            |
| `clear_scan_data`            | `css_selector_list` を空にし、`full_scan_datetime` を空にする（次回Fullスキャンを促す）。`result_vl` と `updated_datetime` は変更しない                                                                                                                                                                                                            |
| `update_image_filename`      | URLが一致する行の `image_filename` に、パスを除いたファイル名を設定する                                                                                                                                                                                                                                                                            |
| `save_data` | ロックを取り、読み込み時または前回の保存から、スキャン結果の項目（`url`、`result_vl`、`updated_datetime`、`full_scan_datetime`、`css_selector_list`、`web_page_type`、`image_filename`）が変わった行だけを集め、その行の `run_code` を現在時刻にして、`SQLiteStateStore.update_scan_results` で `id` ごとに書く（WCM-DS-001 §4、§11.3）。`job_id` を持つときは、それを渡して、ジョブが `running` でなければ何も書かずに `JobLostError` にする。変わった行がなければ DB に触れない。書き込みに失敗したときは例外を送出し、保存の状態を進めないので、次の保存で再度書く |
| `chk_diff`                   | `result_vl` が `before_df` と異なる行のURLを返す。初回（`result_vl` が空）のURLは、ハッシュが設定されるため差分として扱う                                                                                                                                                                                                                          |

注: `update_record_from_dom_tree` は `update_scan_result` とほぼ同じ内容を持つが、互換・単体テスト維持のため保持しており、現行の本流からは呼ばれない。同様に、`web-cheackerV3.py` のローカルの `save_json`、`get_last_modified`、`remove_encoded_chars`、`CSV_COLUMN` と各種パス定数も補助・互換定義として保持し、本流からは呼ばれない。

### 3.3 スキャン方針決定（F-004）

**契約**: `process_url_async(url, index, data_manager, error_list, config, semaphore, browser)` は戻り値を持たない。結果は `data_manager` と `error_list` へ反映する。

```mermaid
flowchart TD
    Start([開始: セマフォ取得]) --> Rec[行の状態を取得<br/>セレクタ・Full日時・種別]
    Rec --> Days[Full日時からの経過日数を算出]
    Days --> QCond{セレクタあり<br/>かつ 経過日数 < 4<br/>かつ 種別あり}
    QCond -->|はい| Quick[Quickスキャン]
    QCond -->|いいえ| Full
    Quick --> QRes{結果あり}
    QRes -->|はい| Common
    QRes -->|いいえ| Full[Fullスキャン]
    Full --> FRes{結果あり}
    FRes -->|なし| FErr[エラー一覧へ追加<br/>clear_scan_data]
    FRes -->|あり| FEmpty{結果なしページ}
    FEmpty -->|はい| EErr[エラー一覧へ追加<br/>clear_scan_data]
    FEmpty -->|いいえ| FTs[Full日時を更新]
    FTs --> Common[ハッシュ算出]
    Common --> Empty2{結果なしページ}
    Empty2 -->|はい| EErr
    Empty2 -->|いいえ| Upd{種別が未設定<br/>または ハッシュが変化}
    Upd -->|はい| Write[update_scan_result]
    Upd -->|いいえ| Time
    Write --> Time[所要時間を確認]
    Time --> TO{timeout_per_url 超過}
    TO -->|はい| TErr[エラー一覧へ追加]
    TO -->|いいえ| End([終了])
    TErr --> End
    FErr --> End
    EErr --> End
```

規則:

1. Quickスキャンの条件は、セレクタ一覧が空でなく、Full実施から4日未満で、`web_page_type` が設定済みであること。
2. Quickが `None` を返した場合は、同じ呼び出しの中でFullへ進む。
3. Fullが `None` を返した場合は、`Full scan returned None` をエラー一覧へ追加し、`clear_scan_data` を呼んで終了する。
4. 「結果なし」と判定された場合（`is_empty_result` が真）は `Empty result page detected` をエラー一覧へ追加し、`clear_scan_data` を呼んで終了する。
5. 更新の判定は、ハッシュが前回の `result_vl` と異なる場合、または `web_page_type` が空（初回）の場合に `update_scan_result` で状態全体を更新する。ハッシュが同じでも、`update_scan_metadata` により `css_selector_list`・`web_page_type`・URL は更新する（`result_vl` と `updated_datetime` は保持する）。これにより、4日ごとのFull再スキャン結果やQuickで先頭へ並べ替えたセレクタ順序も保存される。
6. 所要時間が `scan.timeout_per_url`（既定60秒）を超えた場合、実行中の中断はせず、超過メッセージをエラー一覧へ追加する。
7. 例外は、`Exception` を捕捉してスタックトレースを記録し、`[URL, 例外, 該当行, 行番号]` をエラー一覧へ追加する（`clear_scan_data` は呼ばない）。
8. Quickスキャン経路で `page_changer` 種別によりFullスキャンへ切り替わった場合（3.5）、`full_scan_datetime` は更新されない。また、Quickの入口で実行したFullが `None` を返すと、規則2により続けてFullが再度実行されるため、同じURLへ2回アクセスする（性能への影響のみで、結果は変わらない）。

### 3.4 Fullスキャン（F-005）

**契約**: `extract_main_content(url, browser, count=0, arg_webtype=None)` は `DOMTreeSt` または `None` を返す。

| 手順 | 内容                                                                                                                                                                                                                                                      |
| :--- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1    | `robots.txt` が拒否していれば `None`                                                                                                                                                                                                                      |
| 2    | `setup_page` でページを準備する。失敗したら `None`                                                                                                                                                                                                        |
| 3    | `adjust_page_view`: ページ全体のサイズを測り、ビューポートをそのサイズへ拡大し、最下部へスクロールして2秒待つ                                                                                                                                             |
| 4    | `make_tree`（`wait_for_load=False`）で1回のJS評価により `body` 以下のDOMツリーを作る。空なら `None`                                                                                                                                                       |
| 5    | `WebTypeCHK` でページ種別を判定する。次ページURLがあり再帰回数が3未満なら、ページを閉じて新URLで再帰呼び出しする                                                                                                                                          |
| 6    | `MainContentScorer.find_candidates` で候補を得る。無ければ `None`                                                                                                                                                                                         |
| 7    | 再評価ループ（最大5回）: 最有力候補の子孫を再スコアリングし、先頭が自身であるか自身のスコア以下になるまで、先頭の子孫へ移る                                                                                                                               |
| 8    | `ensure_unique_selector` で、最終候補のセレクタがページ内で複数ヒットする場合に、位置が一致する要素の `nth-of-type` 付き絶対パスへ置換する                                                                                                                |
| 9    | セレクタ候補一覧を作る: 最終候補の子孫のうち再評価順位2〜4位のセレクタ（空を除く）に、最終候補自身のセレクタを先頭へ加える。再評価ループが上限（5回）で終わった場合も、最終候補自身の子孫を再評価したうえで候補を作るため、最終候補の兄弟や親は含まれない |
| 10   | `url` を設定し、`web_type` を決める。`arg_webtype` がある場合は、優先度が高い方（4章）を採用する。`is_empty_result` は偽                                                                                                                                  |
| 11   | `DOMTreeSt.to_dict()` を `data/<ドメイン>.json` に保存する                                                                                                                                                                                                |
| 12   | `finally` でページとコンテキストを解放する（再帰呼び出し前に解放した場合は二重に閉じない）                                                                                                                                                                |

最新ページへ追従した場合、結果の `url` は追従先のURLになる。`update_scan_result` は、この `url` が行のURLと異なるとき、行のURLを追従先へ置換する（監視対象URLが最新ページへ移っていく）。

例外: Playwrightのタイムアウト、Playwrightエラー、HTTPエラー、OSエラーは記録して `None`。それ以外は記録して再送出する。

### 3.5 Quickスキャン（F-006）

**契約**: `quick_extract_content(url, browser, css_selector_list, webtype_str)` は `DOMTreeSt` または `None` を返す。

| 順   | 判定・処理                                                                                                                                                               |
| :--- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1    | 種別が `page_changer` または `not_quickscan` なら、Fullスキャンを実行してその結果を返す                                                                                  |
| 2    | セレクタ一覧が空なら、Fullスキャンを実行してその結果を返す                                                                                                               |
| 3    | `robots.txt` が拒否していれば `None`                                                                                                                                     |
| 4    | 新しいコンテキストでページを開く（`domcontentloaded`、10秒）                                                                                                             |
| 5    | 各セレクタを順に試す。クラス名中のコロンはエスケープする。要素出現を5秒待ち、`make_tree`（`wait_for_load=False`, `include_children=False`）でその要素1ノード分を取得する |
| 6    | 最初に成功したセレクタを一覧の先頭へ移し、`css_selector` と `css_selector_list` に設定する                                                                               |
| 7    | すべて失敗したら `None`                                                                                                                                                  |
| 8    | 成功時は `url` と `web_type` を設定して返す                                                                                                                              |

注: Quickの成功結果では `is_empty_result` は偽のまま（品質評価を行わない）。コンテキストは `finally` で閉じる。

### 3.6 メインコンテンツのスコアリング（F-007）

候補選定の第1段階（`find_candidates`）と、絞り込みの第2段階（`score_parent_and_children`）の2段階で評価する。

**候補として無効なノード**: タグが空、タグが `NAV`・`ASIDE`・`HEADER`・`FOOTER`・`MENU`・`BODY`・`HTML`、面積が100px²未満。

**基本スコア**（2段階で共通）: 次の項目の積。

| 項目           | 内容                                                                                            |
| :------------- | :---------------------------------------------------------------------------------------------- |
| 画面占有率     | 要素面積 ÷ 評価領域面積。ガウス関数（中心0.8、標準偏差0.3）で倍率化                             |
| 横位置（中心） | 評価領域に対する中心X比。正規分布（平均0.5、標準偏差0.35）の確率密度                            |
| 縦位置（上端） | 評価領域に対する上端Y比。正規分布（平均0.5、標準偏差0.35）の確率密度                            |
| 幅             | 評価領域に対する幅比。ガンマ分布（形状6.7、尺度0.11）の確率密度                                 |
| 高さ           | 高さ比（上限0.9）の1.5乗                                                                        |
| リンク数       | 0件は0.1。6件以下は平均6、標準偏差5、6件超は標準偏差30のガウス関数。重み1.0                     |
| テキスト量     | 0文字は0。50文字以下は平均50、標準偏差40、50文字超は標準偏差1000のガウス関数。重み1.5（べき乗） |

**段階別の加算**:

- 第1段階: `<main>` タグ、または `id` に `main`（大文字小文字不問）を含む要素へ +0.5。
- 第2段階: 基準を最上位ノードの深さとした相対深さに対し、`4^(相対深さ ÷ 5)` を掛ける。

**再評価**: 親要素の位置を原点、親要素のサイズを評価領域として、親自身と全子孫を再スコアリングする。

### 3.7 ページ種別判定・ページ準備・robots.txt・撮影（F-008、F-009）

#### ページ種別判定（`WebTypeCHK`）

| 項目               | 内容                                                                                                                                                                                                                |
| :----------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 種別               | `plane`（優先度1）、`page_changer`（優先度2）、`not_quickscan`（優先度3）。優先度の高い方を採用する                                                                                                                 |
| 判定               | 監視URLに `page` + 区切り（`-`・`=`・`/` のいずれか、省略可）+ 数字を含み、`page` の直前が英数字でなければ（例: `homepage2` は対象外）`page_changer`、それ以外は `plane`。`not_quickscan` は自動判定されない        |
| 最新ページ追従     | 同一ドメインのリンクのうち、`page` + 区切り（`-`・`=`・`/` のいずれか、省略可。`page` の直前が英数字でないもの）+ 数字の最大番号を持つものを探す。現在のURLの番号より大きい場合のみ、絶対URLに解決して次のURLとする |
| 不明な文字列の扱い | `WebType.from_string` は未知の値、非文字列を `plane` として扱う。`PageMonitor.should_check_update` と `get_watch_url` は単体テスト・互換維持のため保持しており、現行の本流からは呼ばれない                          |

#### ページ準備（`setup_page`、`close_page`）

- 1920×1080のコンテキストを作成し、`domcontentloaded` を10秒、`body` の出現を10秒、ネットワークアイドルを15秒（超過は警告して続行）待つ。
- 失敗時は作成済みのページとコンテキストを個別に解放して `None`（想定外の例外は再送出）。
- `close_page` はページとそのコンテキストを閉じる。閉じる処理の失敗は記録のみ。

#### robots.txt（`is_url_allowed`）

- オリジン（スキーム＋ホスト）ごとに1回だけ取得してキャッシュする。取得失敗（`None`）もキャッシュする。オリジン単位のロックで同時取得を防ぐ。
- URLの解析ができない場合、`robots.txt` が無い場合、取得できない場合は許可（真）とする。
- 判定は、ユーザーエージェント `*` として `can_fetch` を用いる。

#### スクリーンショット（`save_screenshot`）

- 入力URLごとに順次処理する。URLが不正または `robots.txt` が拒否している場合は `None` を結果に入れる。
- 成功時は保存したファイルパス、失敗時は `None` を、入力と同じ順序で返す（呼び出し側は添字で対応付ける）。
- 1920×1080のコンテキストで `load` を30秒待ち、フルページ画像を保存し、指定幅（高さは縦横比維持）へ縮小して上書きする。最大3回試行し、間隔は2秒。
- ファイル名は `<ドメイン（. を _ に置換し禁止文字も _ に置換）>_<パス最終要素（禁止文字を _ に置換）>_<パスのMD5先頭8桁>.png`。同じURLは同名で上書きされる。ポート番号の `:` 等も `sanitize_filename_part` で `_` へ置換される。

### 3.8 品質評価と検索妥当性検証（F-010、F-011）

`search_quality.evaluate.evaluate_search_quality(url, browser, search_query)` は、監視本流とは独立した任意機能である。`search_quality` パッケージは `content_extractor`（抽出処理）を利用するが、`content_extractor` は `search_quality` を参照しない。単体実行は `python -m search_quality.evaluate <URL> --query <クエリ>`（`src` を `PYTHONPATH` に加える）。

| 段階 | 処理                                                                                                                                                                                                 |
| :--- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0    | `extract_main_content` を実行する。`None` なら `None`                                                                                                                                                |
| 1    | 「結果なし」判定（`is_no_results_page`）: 本文にキーワードが含まれる、または「結果なし」セレクタが存在すれば真。期待される結果コンテナが存在すれば偽。いずれも見つからなければ真                     |
| 2    | 結果アイテムの定量化: 子要素の `class` が最も繰り返されるノード（繰り返し数×純度が最大）を結果コンテナとし、リンクを1件以上持ち、10語以上のテキストを持つ子を有効アイテムとする。0件なら「結果なし」 |
| 3    | 関連性スコア = 0.2×ジャカード + 0.3×TF-IDFコサイン + 0.5×埋め込みコサイン。平均・分散・最大を算出する                                                                                                |
| 4    | SQS = 100 ×（ln(件数+1)×0.2 + 平均×0.4 − 分散×0.2 + 最大×0.2）。下限0。60以上は `Valid`、20以上は `Low Quality`、それ未満は `Invalid/Empty`（重みと閾値は `quality_config.json`）                    |

- 現状、`is_empty_result` を真にするのは品質評価だけである。品質評価は本流から呼ばれないため、3.3 の「結果なしページ」の分岐は通常到達しないが、`search_quality` 連携時および DTO 互換用の防御分岐として保持している。
- 「結果なし」の判定語・セレクタは `src/search_quality/config/no_results_config.json`。設定ファイルが無い、またはJSONが不正な場合は、実装内の既定値を使う。
- `RelevanceScorer` は `scikit-learn` と `sentence-transformers` が無ければ `ImportError` を送出する（埋め込みモデルは `all-MiniLM-L6-v2`）。
- 品質評価は、メインコンテンツ抽出のためにページを開いた後、判定のために同じURLを再度開く（2回アクセスする）。2回目の `setup_page` が失敗した場合は、評価を行わず抽出結果をそのまま返す（`quality_category` は空のまま）。

`search_and_validate.main(keyword)`: Googleの検索結果のURLを取得し、上位5件を品質評価する。カテゴリが `Valid` で、本文にキーワードが含まれるものを「妥当」として一覧に出す。

### 3.9 通知（F-012）

| 通知種別   | 送信条件                                                                                       | 内容                                                                                                                                                                                 |
| :--------- | :--------------------------------------------------------------------------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 更新通知   | 差分URLが1件以上で、`notification.type` が `email`                                             | HTML本文（URL、安全なURLのみリンク、画像は `cid` 参照）。画像は撮影成功分だけ添付し、失敗分および `screenshot.enabled` が偽で画像一覧が空のときも各URLに「取得失敗」と表示される仕様 |
| エラー通知 | エラー一覧が1件以上で、`notification.type` が `email` かつ `notification.notify_on_error` が真 | エラー一覧を箇条書きにしたHTML。各要素はエスケープする                                                                                                                               |

- `send_email`: Gmail の `smtp.gmail.com:587` に接続し、STARTTLS後にログインして1通送る。件名は空文字、受信者は `mail.yaml` の `gmail.receiver_mail`。画像の `Content-ID` は、画像一覧の添字による `image_<添字>`。タイムアウトと再試行は設定していない。`finally` により例外発生時も SMTP 接続を確実に閉じる。
- HTML本文の `cid` は、画像一覧のうち `None` でないものの添字から `image_<添字>` として生成する。メール側の `Content-ID` と同じ規則で対応する。

### 3.10 横断基盤（F-013）

| 機能                           | 契約                                                                                                                                                                                                    |
| :----------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `setup_logger`                 | ロガー名ごとに1度だけハンドラーを構成する。標準出力はINFO以上（色付き可）、ファイルはDEBUG以上で10MB・5世代。`level` 引数は現状反映されない（ロガー自体はDEBUG固定）                                    |
| `util_handle_path`             | 末尾が区切り文字（`/`、`\`）ならディレクトリ（`custom_filename` 指定時はその配下のファイル）、拡張子があればファイル、無ければディレクトリを、無ければ作成する。権限は変更せず、作成不可の場合は `None` |
| `sanitize_filename_part`       | ファイル名に使えない文字（山括弧、コロン、二重引用符、スラッシュ、バックスラッシュ、縦線、`?`、`*`、制御文字）を `_` に置換する                                                                         |
| `ensure_file`、`ensure_dir`    | 無ければ空ファイル・ディレクトリを作成する。失敗時は `None`。`util_handle_path` から呼ばれる                                                                                                            |
| `get_domain`                   | URLのネットロケーション部を返す                                                                                                                                                                         |
| `utils.file_handler.save_json` | `<directory>/<ドメイン（ファイル名に使えない文字は _ に置換）>.json` に整形JSON（UTF-8、日本語はそのまま）で保存する。既定ディレクトリは `data`                                                         |
| `create_shortcut`              | 仮想環境の有無を確認して `src/web-cheackerV3.py` を起動するバッチ `cheack.bat` を生成する（リポジトリ内の `cheack.bat` も同内容）                                                                       |

### 3.11 SQLite永続化ストアとWeb認証基盤（F-014、F-015）

#### SQLite永続化ストア（`src/storage/sqlite_store.py`）

- **原子書き込みヘルパー `atomic_write_text(target, content, encoding="utf-8")`**（D-3 で設定を DB に移したため、現行の呼び出し元はない）:
  - 対象ファイルの親ディレクトリを必要に応じて作成し、`tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False)` で一意な一時ファイルへ書き込んだ後、`os.replace(tmp_path, target)` で原子置換する。失敗時は `finally` で一時ファイルを `unlink(missing_ok=True)` する。
- **URL検証 `validate_http_url(url)`**:
  - 文字列型・前後空白除去後の非空・制御文字（`[\x00-\x1f\x7f]`）不使用・`http`/`https` スキーム・有効な `netloc` を検証する。不正時は `InvalidUrlError`（`ValueError` サブクラス）を送出する。
- **`SQLiteStateStore(db_path)`**:
  - 接続時は `timeout=5.0`、`isolation_level=None`、`PRAGMA foreign_keys=ON`、`PRAGMA busy_timeout=5000` を設定し、初期化時に `ensure_database`（下の「スキーマの版管理と移行」）を呼ぶ。表は、版を確認してから、新しい DB のときだけ作る。スキーマ詳細は WCM-DS-001 §11 を正本とする。省略可能な引数 `clock`（現在時刻を UTC で返す関数）は、ジョブの時刻に使う。テストで固定の時刻を入れるためのもので、実時間の `sleep` に頼らずに時間切れを確かめられる。ジョブの時刻は、文字列の比較が時刻の順になるよう、マイクロ秒を常に付けた ISO 8601 UTC（`...%S.%fZ`）で書く。生きていることを示す時刻の更新間隔 `JOB_HEARTBEAT_INTERVAL_SECONDS`（30 秒）と、時間切れ `JOB_TTL_SECONDS`（180 秒）は、モジュールの定数で、呼び出しのたびに読む（テストで差し替える）。

| メソッド / 操作                                                                                                                                                                                       | 契約・制御内容                                                                                                                                                                                                                                                                       | 例外・境界挙動                                                                         |
| :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------- |
| `import_url_file_once(profile, json_path)` | 旧 `cheacker_url.json` を、プロファイルごとに一度だけ取り込む。`url_imports` に記録があれば読まない（`already_imported`）。ファイルが無ければ何も記録しない（`no_file`）。ファイルを読み、`BEGIN IMMEDIATE` の中で記録を確かめ直してから、DB にない URL を足し、同じ URL は `run_code` が新しい側の内容を残し、`url_imports` に記録する。コミットのあと、ファイルの名前に `.imported`（あれば `.imported.1` から連番）を付ける。結果は `UrlImportResult`（追加・更新・DB を残した・無視した件数、変更後の名前） | 読めないファイルは `UrlFileUnreadableError`（終了コード 81）。ファイルも DB も変えない。名前の変更に失敗しても取り込みは有効（警告ログ） |
| `update_scan_results(profile, updates, job_id=None)` | スキャン結果の項目を、`updates` の各要素の `id`（と `profile`）の行だけ、`BEGIN IMMEDIATE` の中で更新する。更新できる項目は `run_code`、`result_vl`、`updated_datetime`、`full_scan_datetime`、`css_selector_list`、`web_page_type`、`image_filename`、`url`。更新した行数を返す。すでに削除された行は何も更新せず、追加された行には触れない（#115）。`job_id` を渡したときは、同じ `BEGIN IMMEDIATE` の中で、そのジョブが `running` であることを確かめてから書く（`updates` が空でも確かめる）。`job_id` を渡さない呼び出しは、確かめない | `job_id` のジョブが `running` でなければ、何も書かずに `JobLostError`（終了コード 83）。`url` の変更先がすでに別の行にある場合は、`url` の変更だけをやめて他の項目を書く（警告ログ）。不正な `url` は変更を無視する。失敗したときは ROLLBACK |
| `get_profile_config(profile, common_config_path)` | 節ごとに、`profile_config` の行の値（NULL でなければ。出どころ `profile`）、`common_config_path`（毎回読む）のその節（`common`）、空（`default`）を選び、`ProfileConfig` を返す。各節は値・出どころ・版番号（行が無ければ None）を持つ。全体の出どころは、どれかの節が `profile` なら `profile`、そうでなく `common` の節があれば `common`、無ければ `default`。`config` は出どころが `default` でない節の「節 → 項目」 | 共通の設定が読めない・辞書でないときは、空として扱う（警告ログ）。不正なプロファイル名は `InvalidProfileError` |
| `save_profile_config(profile, changes, common_config_path)` | `changes` は `{節: ConfigSectionChange(revision, value)}`。値を一元定義で検査してから、1つの `BEGIN IMMEDIATE` の中で、全節の版番号を今の行（無ければ None）と比べ、すべて一致したら、節ごとに `revision_sequence` を1つ進めた番号で行を書く（`value` が None なら、行を消さずに NULL にする）。保存後の `ProfileConfig` を返す | 1つでも違えば何も書かずに `ConfigRevisionConflictError(conflicts)`（衝突した節の今の値・出どころ・版番号）。検査の失敗・許可していない節・空の `changes` は `ConfigValidationError` |
| `replace_changed_sections(profile, config, common_config_path)` | 非推奨（互換の PUT 用。画面側の次の変更で削除する）。廃止した項目を取り除き、値を検査したうえで、`BEGIN IMMEDIATE` の中で各節を今効いている値と比べ、違う節だけを版番号を確かめずに書く | 検査の失敗は `ConfigValidationError` |
| `import_config_file_once(profile, yaml_path)` | プロファイルの `config.yaml` を、プロファイルごとに一度だけ取り込む（WCM-DS-001 §11.3）。`config_imports` に記録があれば読まない（残ったファイルは警告）。ファイルが無ければ何も記録しない。ファイルにある節はそのまま、ない節は既定値で、DB に行がある節は残して、行と記録を同じトランザクションで書き、コミットのあと、名前に `.imported` を付ける。結果は `ConfigImportResult`（ファイルから・既定値で・DB を残した節、警告、変更後の名前） | 読めないファイルは `ConfigFileUnreadableError`（終了コード 81）。ファイルも DB も変えない。名前の変更に失敗しても、取り込みは有効（警告ログ） |
| `count_profile_data(profile)` | プロファイルの `urls`、`scan_jobs`、値を持つ設定の節（`value_json` が NULL でない行）の件数を `ProfileDataSummary` で返す（管理用 CLI の確認の表示に使う） | 不正なプロファイル名は `InvalidProfileError` |
| `delete_profile_data(profile, *, before_write=None)` | 1つの `BEGIN IMMEDIATE` の中で、時間切れのジョブを `failed` にしたあと、未終了のジョブがないことを確かめ、`before_write` を呼び、`urls` と `scan_jobs`（履歴）の行を消す。設定の節の行は消さず、値を持つ行だけを値 NULL にして、節ごとに `revision_sequence` から新しい版番号を振る（巻き戻さない）。取り込みの記録（`url_imports`、`config_imports`）は残す。消した件数を返す | 未終了のジョブがあれば何も変えずに `ScanAlreadyRunningError`（終了コード 82）。`before_write` の例外でも何も変えない（ROLLBACK） |
| `replace_profile_data(profile, *, url_records=None, url_source_name, config_sections=None, config_source_name, before_write=None)` | 前の版から戻ってきたときの取り込み直し。1つの `BEGIN IMMEDIATE` の中で、未終了のジョブがないことを確かめ、`before_write`（バックアップ）を呼んでから書く。`url_records` があれば、そのプロファイルの `urls` を消して入れ直し（不正な URL・重複は読み飛ばし）、`url_imports` を上書きする。`config_sections` があれば、許可するすべての節の行を（ファイルにない節は WCM-DS-001 §6 の既定値で）書き、節ごとに新しい版番号を振り、`config_imports` を上書きする。結果は `ProfileReplaceResult`（消した・入れた・読み飛ばした URL の件数、書いた節の数） | 両方が None なら `ValueError`。未終了のジョブがあれば `ScanAlreadyRunningError`。`before_write` の例外を含め、失敗したときは何も変えない |
| `update_config_items(profile, updates, common_config_path)` | 管理用 CLI の `config set`。`updates`（`{節: {項目: 値}}`）の項目だけを `section_errors` で検査し、1つの `BEGIN IMMEDIATE` の中で、今効いている節の値（一元定義にある項目だけ）を既定値で補った上に項目を重ねて、変えた節の行を、節ごとに新しい版番号で書く。保存後の `ProfileConfig` を返す。読み取りと書き込みが同じトランザクションなので、版番号の衝突は起きない | 検査の失敗・空の `updates`・許可していない節と項目は `ConfigValidationError`（何も書かない）。書く途中の失敗は ROLLBACK（通し番号も進まない） |
| `reset_config_sections(profile, sections, common_config_path)` | 管理用 CLI の `config reset`。`sections`（None なら許可するすべての節）のうち、値を持つ行だけを、消さずに値 NULL にして、新しい版番号を振る。戻した節の名前と、保存後の `ProfileConfig` を返す。すでに共通の設定を使っている節は変えない | 許可していない節は `ConfigValidationError` |
| `list_urls(profile)`                                                                                                                                                                                  | 対象プロファイルの監視 URL を `id ASC` で正規化済み辞書リストとして返す                                                                                                                                                                                                              | `css_selector_list` は JSON 文字列から `list[str]` へ復号                              |
| `add_url(profile, url)`                                                                                                                                                                               | `validate_http_url` 検証後に `urls` へ挿入し、作成レコードを返す                                                                                                                                                                                                                     | 重複（`UNIQUE(profile, url)` 違反）時は `DuplicateUrlError`                            |
| `delete_url(profile, url)`                                                                                                                                                                            | 対象プロファイル・URL の行を削除し、削除有無（真偽）を返す                                                                                                                                                                                                                           | -                                                                                      |
| `try_create_running_job(profile, trigger_source="web")` | 同じ `BEGIN IMMEDIATE` の中で、まずこのプロファイルの時間切れのジョブ（未終了で、`COALESCE(heartbeat_at, started_at)` が `JOB_TTL_SECONDS` より古い）を、条件付きの `UPDATE` で `failed`（`error_message` に時間切れ）にする。そのあとで、未終了（`queued` / `running`）のジョブの有無を確かめ、無ければ UUID v4 を採番して、`status='running'`、`heartbeat_at` を現在時刻にした行を挿入する。`trigger_source` は `web`（正本サーバー）と `cli`（CLI の直接起動） | 既に未終了のジョブがあれば `ScanAlreadyRunningError(job_id)`（`exit_code` 82）。部分一意インデックスが、この検査を通さない `INSERT` も拒む |
| `adopt_job(job_id, profile)` | 正本サーバーが登録したジョブを、CLI が引き継ぐ。ジョブが存在し、プロファイルが一致し、`running` のときだけ、`heartbeat_at` を更新して、そのジョブを返す | それ以外は `JobNotOwnedError(job_id, reason)`（`exit_code` 83）。ジョブは変えない |
| `touch_job(job_id)` | `status = 'running'` のときだけ `heartbeat_at` を現在時刻にする条件付きの `UPDATE`。更新できたら True | 更新できなければ False（ジョブを失った。存在しない・終了している） |
| `fail_stale_jobs(ttl_seconds=None, reason=...)` | 全プロファイルの時間切れの未終了のジョブを、`status` が未終了で `COALESCE(heartbeat_at, started_at)` が古いことを同じ `UPDATE` の `WHERE` で確かめて、`failed` にする。更新した件数を返す（`ttl_seconds` の省略時は `JOB_TTL_SECONDS`）。確かめと更新の間に更新されたジョブは対象にならない | - |
| `cancel_job(job_id, reason=...)` | 未終了のジョブだけを、条件付きの `UPDATE` で `cancelled`（`error_message` に理由）にする。更新できたら True。`cancelled` は失敗（`failed`）とは別の終了状態で、取り消しはこの関数だけが行う。持ち主の CLI は、次の `touch_job` が False を返して気づく | 存在しない・すでに終了していれば False（何も変えない） |
| `is_job_running(job_id)` | ジョブが `running` か（メールの直前の確認に使う） | 存在しなければ False |
| `finish_job_if_running(job_id, status, exit_code=None, error_message="", summary=None)` | `status`（`succeeded` / `failed` のみ許可。`cancelled` は `cancel_job` だけが付ける）と終了時刻・終了コード・エラー・`summary_json` を、未終了のジョブにだけ、条件付きの `UPDATE` で確定する。更新したら True。すでに終わっているジョブ（`failed` にされた、`cancelled` にされた）は上書きせず False | 不正な `status` は `ValueError` |
| `finish_job(job_id, status, exit_code=None, error_message="", summary=None)` | `finish_job_if_running` を呼び、今のジョブ（辞書）を返す薄い入口。更新したかどうかは返さない（知りたいときは `finish_job_if_running`）。すでに終わっているジョブは、上書きせずにそのまま返す | 不正な `status` は `ValueError`。ジョブが無ければ `None` |
| `get_job(job_id)` / `list_jobs(profile=None, limit=20)`                                                                                                                                               | 単一ジョブ取得、または `started_at DESC` での履歴一覧取得（`limit` は `1..100` にクランプ）                                                                                                                                                                                          | `get_job` は未存在時 `None`                                                            |
| `relay_*` 群（`relay_create_room` / `relay_get_room` / `relay_get_control_response` / `relay_commit_control` / `relay_append_events` / `relay_list_expired_lease_rooms` / `relay_next_lease_expiry`） | `@csu/relay` の `RelayStorePort` 契約に対応し、`BEGIN IMMEDIATE` 内でルーム状態 CAS（`expectedControlSeq`・`expectedHolderId`・`expectedLeaseExpiresAt`）、冪等応答キャッシュ保持/期限削除、`(target_id, event_id)` 重複排除付きイベント追記、期限切れリース一覧・次回期限取得を実行 | 非文字列・空文字・NUL 文字を含む `roomId` / `tenantId` / `requestId` 等は `ValueError` |

#### スキーマの版管理と移行（`src/storage/migration.py`、`src/storage/migrate_cli.py`）

スキーマの版と互換の印の意味、版の一覧、バックアップの置き場所は WCM-DS-001 §11.4 を正本とする。判断の理由は ADR-005 を参照する。

**開くときの判定（`ensure_database(conn, db_path)`）**: 表を作る前に `inspect_database` で `user_version`、`urls` の有無、`schema_meta` の有無と互換の印を読み、`decide` で動作を決める。

| DB の状態                                                                 | 動作                                                                                                               |
| :------------------------------------------------------------------------ | :----------------------------------------------------------------------------------------------------------------- |
| `user_version` が 0 で `urls` の表がない（新しい DB、空のファイルを含む） | `BEGIN IMMEDIATE` を取り、確かめ直してから、最新の形で作る。複数のプロセスが同時に開いても1回だけ作る              |
| `user_version` が 0 で `urls` の表がある（版を記録する前の DB）           | `SchemaMigrationRequiredError`（終了コード 78）。DB は変えない                                                     |
| `user_version` が 1 以上で `schema_meta` の表または互換の印がない         | `SchemaIncompatibleError`（終了コード 79）                                                                         |
| `user_version` がコードの版と同じ                                         | そのまま開く                                                                                                       |
| `user_version` がコードの版より小さい                                     | `SchemaMigrationRequiredError`（終了コード 78）                                                                    |
| `user_version` がコードの版より大きく、互換の印がコードの版以下           | そのまま開く                                                                                                       |
| `user_version` がコードの版より大きく、互換の印がコードの版を上回る       | `SchemaIncompatibleError`（終了コード 79）。移行のコマンドが取ったバックアップを戻すか、新しい版を使うよう案内する |

- WAL への切り替え（`enable_wal`）は、すでに WAL なら行わない。切り替えが `database is locked` になったときは、5 秒まで短く待って再試行する。
- 例外のメッセージは運用者向けで、移行のコマンドと `--dry-run` を案内する。

**移行（`migrate_database(db_path, *, dry_run=False, confirm_fail_running_jobs=False, now=None) -> MigrationReport`）**: DB のファイルがなければ `FileNotFoundError`。ある場合は次の順に行う。

1. WAL にする（ドライランでは DB のファイルを変えないため行わない）。
2. `BEGIN IMMEDIATE`。
3. 状態を判定する。移行が不要なら `ROLLBACK` して `up_to_date` を返す。開けない状態なら `SchemaIncompatibleError`。
4. 未終了（`queued` / `running`）のジョブで、運用者の確認が要る場合を調べる。版 0 の DB は、未終了のジョブすべて（前の版の記録には、生きていることを示す時刻がなく、動いているかを判定できないため）。版 1〜3 の DB は、同じプロファイルに未終了のジョブが2件以上ある分（版 4 の部分一意インデックスを作れないため）。1件以上あり、`confirm_fail_running_jobs` がなければ、`MigrationBlockedError`（終了コード 80、重なりの場合は `duplicate=True` で、メッセージが変わる）で止まる。ドライランは止まらず、`blocked` に記録し、流す予定の移行の一覧だけを示す（重なったまま流すと、インデックスを作れずに失敗するため、実際には流さない）。
5. 空でない DB は、別の接続から `Connection.backup` でバックアップを取る（ドライランと新しい DB は取らない）。書き込みのロックを取ったあとなので、バックアップと移行の間に書き込みは入らない。
6. 確認フラグがあれば、4. の対象を `failed` にする。版 0 の DB は未終了のすべて、版 1〜3 の DB の重なりは、プロファイルごとに最も新しい1件（開始が同じなら ID が大きい方）を残した、古い分。
7. 移行を `executescript` を使わず1文ずつ流し、`user_version` と互換の印（上げるだけで、下げない）を書く。
8. ドライランは `ROLLBACK`、それ以外は `COMMIT`。途中で失敗したときは `ROLLBACK` して DB は移行前のまま残る。

`MigrationReport` は、移行前後の版、新しく作ったか、移行が不要か、流した移行の説明、未終了のジョブ（`running_jobs`）とその種類（`running_jobs_kind`: `all` は版 0 の未終了のすべて、`duplicate` は同じプロファイルで重なっている分）、`failed` にした件数、互換の印、バックアップのパスを持つ。

**移行のコマンド（`python -m storage.migrate_cli`）**: `--db`（既定 `data/web_cheacker.db`）、`--dry-run`、`--confirm-fail-running-jobs`、`--base-dir`（既定 `.`）を受け付ける。移行のあと、`--base-dir` 配下の `users/*/cheacker_url.json` と `users/*/config.yaml`（共通の `users/config.yaml` と、不正なプロファイル名のディレクトリは除く）を、プロファイルごとに一度だけ取り込む（ドライランは、予定を表示するだけ）。成功は終了コード 0、DB がなければ 1、`SchemaError` はその `exit_code`（78、79、80）、読めない取り込み元ファイルがあれば 81 で終わる。管理用 CLI（3.14）の `migrate` は、この処理に引数をそのまま渡して呼ぶ。

#### Web認証・署名付き Bearer トークン管理（`src/web_api/auth.py`）

- **パスワードハッシュ（`hash_password` / `_verify_pbkdf2_hash`）**:
  - PBKDF2-HMAC-SHA256（既定 `iterations=200_000`、ソルト 16 バイト乱数）により `pbkdf2_sha256$<iterations>$<hex_salt>$<hex_digest>` 形式で生成し、`hmac.compare_digest` による定数時間比較で検証する。
- **`AuthConfig`（不変 dataclass）**:
  - `from_env(env=None)` で `WCM_AUTH_TOKEN`（`static_token`）、`WCM_AUTH_PASSWORD`（`password_plain`）、`WCM_AUTH_PASSWORD_HASH`（`password_hash`）、`WCM_TOKEN_SECRET`（未設定時は `secrets.token_hex(32)`）、`WCM_TOKEN_TTL_SECONDS`（既定 `86400`、最小 `60` 秒）を読み込む。
  - `is_configured`: `static_token`、`password_plain`、`password_hash` のいずれかが非空のとき真（フェイルクローズ判定の基準）。
  - `login_enabled`: `password_plain` または `password_hash` が非空のとき真。
  - `verify_password(candidate)`: `password_hash` 優先で検証し、不一致または未設定時は `password_plain` を `hmac.compare_digest` で比較する。
  - `issue_token(subject="operator", now=None)`: `{"sub": subject, "iat": issued_at, "exp": expires_at}` の最小 JSON を Base64URL（パディング除去）で符号化し、`token_secret` による HMAC-SHA256 署名を `.` で連結したステートレストークンと `expires_at` を返す。
  - `verify_bearer_token(token, now=None)`: 先に `static_token` と定数時間比較（一致時は `"api-token"` を返却）し、不一致時は署名トークンとして `.` 分割・HMAC-SHA256 署名検証・有効期限（`exp > now`）・`sub` 非空を検証する。無効時は `None`。

### 3.12 Web APIサーバー・ジョブ実行・静的配信（F-016、`src/web_api/server.py`）

**契約**: `create_app(base_dir=".", db_path=None, auth_config=None, scan_runner=None, static_dir=None, login_max_attempts=5, login_fail_delay=0.5, relay_upstream_url=None, base_path=None)` は `aiohttp.web.Application` を構築して返す（`relay_upstream_url` 省略時は環境変数 `WCM_RELAY_UPSTREAM_URL`、`base_path` 省略時は `WCM_BASE_PATH` を参照）。`scan_runner` は `async (profile, job_id) -> int`（スキャンの CLI の終了コードを返す）で、省略時は、CLI をサブプロセスとして起動する既定の実装を使う。CLI エントリポイント `main(argv=None)` は `--host`（既定 `127.0.0.1`）、`--port`（既定 `8080`）、`--base-dir`（既定 `.`）、`--base-path`、`--relay-upstream-url` を受け付ける。

#### 起動検証・ミドルウェア・レート制限・I/O退避

1. **フェイルクローズ起動チェック**: `not resolved_auth.is_configured` の場合、`create_app` は常に `ValueError` を送出して起動を拒否する（無認証モードは無効）。
2. **起動時のジョブと、シャットダウン制御**: 起動時に、未終了の `scan_jobs` をまとめて `failed` にはしない（持ち主のスキャンの CLI が動いている場合があるため）。止まったジョブは、生きていることを示す時刻の時間切れで `failed` になる（ジョブの登録、ジョブの一覧・取得）。`on_shutdown` では `_BackgroundTasks.cancel_all()` により実行中バックグラウンドスキャンタスクをキャンセルし、完了を待機する。キャンセルされた `_execute_scan_job` は、起動した CLI を終わらせ、ジョブがまだ未終了のときだけ `failed` にする（下の「スキャンジョブ実行ライフサイクル」）。
3. **スキーマの版の確認**: `create_app` の `SQLiteStateStore` の生成で、DB のスキーマの版を確認する（3.11）。古い DB や互換でない DB では `SchemaError` を送出し、`main` が移行のコマンドを案内して、その `exit_code`（78、79）で終了する。
4. **認証ミドルウェア（`_auth_middleware`）**:
   - 公開ルート（`GET /api/health`、`POST /api/auth/login`）および `/api`・`/relay` プレフィックス以外のパス（SPA 静的配信）はトークン検証をスキップする。
   - 未構成時も含め、上記以外の API / relay リクエストは `Authorization: Bearer <token>`（SSE `GET .../notifications` のみ `?token=` クエリ許可）を `verify_bearer_token` で検証し、無効時は `401 {"error": "unauthorized"}` を返す。
5. **ログインレート制限（`_LoginRateLimiter`）**:
   - クライアント IP（`request.remote or "unknown"`）単位のスライディングウィンドウ（既定 `max_attempts=5`、`window_seconds=60.0`、`fail_delay_seconds=0.5`）。
   - ウィンドウ内の失敗回数が上限以上なら認証検証前に `429 rate_limited` と `Retry-After` ヘッダを返す。パスワード不一致時は失敗時刻を記録し、`fail_delay_seconds` スリープしてから `401 invalid_credentials` を返す。成功時はカウンタを `reset` する。
6. **非同期スレッド退避（`asyncio.to_thread`）**:
   - SQLite 操作（旧ファイル（`cheacker_url.json`、`config.yaml`）の取り込み、URL 一覧/追加/削除、設定の取得・保存、ジョブ登録/完了）、ログ一覧取得・末尾読取はすべて `asyncio.to_thread` へ逃がし、aiohttp イベントループをブロックしない。
7. **入力・パス検証**:
   - プロファイル名は `storage.app_config.validate_profile_name`（`[A-Za-z0-9_-]{1,64}` 一致かつ予約名 `sample` 除外。CLI の設定のメソッドと共有）で検査し、さらに `users/<profile>` が `users/` 配下の実在ディレクトリであることを `is_relative_to` で検証する（不正・不在時は `404 profile_not_found`）。
   - 画像およびログの `filename` は `_resolve_safe_child` で空・`.`・`..`・`/`・`\` を拒否し `is_relative_to` でディレクトリトラバーサルを遮断する（不正時 `400 invalid_filename`）。

#### スキャンジョブ実行ライフサイクル（`_handle_start_scan` / `_execute_scan_job`）

```mermaid
sequenceDiagram
    participant C as Web UI / Client
    participant API as Web API / _handle_start_scan
    participant DB as SQLiteStateStore
    participant Sub as web-cheackerV3.py（ジョブの持ち主）

    C->>API: POST /api/profiles/profile/scans
    API->>DB: import_url_file_once・import_config_file_once（読めなければ 409 url_file_unreadable / config_file_unreadable）+ try_create_running_job（時間切れのジョブを先に failed にする）
    alt 実行中ジョブあり
        DB-->>API: ScanAlreadyRunningError
        API-->>C: 409 scan_already_running
    else 開始可能
        DB-->>API: job（status=running、trigger_source=web、heartbeat_at）
        API->>API: create_task（_execute_scan_job）& track
        API-->>C: 202 Accepted（job）
        API->>Sub: subprocess_exec（sys.executable, web-cheackerV3.py, profile、環境変数 WCM_DB_PATH・WCM_JOB_ID）
        Sub->>DB: adopt_job（heartbeat_at を更新）
        loop 30 秒ごと（別スレッド）
            Sub->>DB: touch_job（False ならジョブを失った）
        end
        Sub->>DB: update_scan_results（job_id 付き。running を確かめて URL の行ごとに更新）
        Sub->>DB: finish_job_if_running（succeeded / failed）
        Sub-->>API: 終了コード
        API->>DB: まだ未終了のときだけ finish_job_if_running（failed）
    end
```

- **ジョブの持ち主は CLI**: 成功・失敗・件数（`summary.url_count`）は CLI が記録する。`_execute_scan_job` は、件数を数えず、CLI が自分で終えたジョブを書き換えない。
- **runner の呼び出し**: `scan_runner(profile, job_id)`。既定の実装は、環境変数 `WCM_JOB_ID` に `job_id`、`WCM_DB_PATH` にサーバーの DB のパスを入れて CLI を起動する（引数は、これまでどおりプロファイル名だけ）。
- **runner のあとの処理**: runner が終わったあと、ジョブがまだ未終了のとき（CLI が自分で終えられなかった）だけ、条件付きの更新（`finish_job_if_running`）で `failed` にする。終了コードが 0 以外なら `Scan process exited with code N.`（`exit_code` に N）、0 なのにまだ未終了なら `Scan process exited without finishing the job.`。runner の例外は `Unexpected error (<例外の種類>).`。
- **サーバーの停止（`CancelledError`）**: 既定の runner は、`CancelledError` を受けたら、CLI に `terminate()` し、`RUNNER_TERMINATE_WAIT_SECONDS`（既定10秒）待って、終わらなければ `kill()` してから、`CancelledError` を再送出する。そのあと `_execute_scan_job` が、ジョブがまだ未終了なら、条件付きで `failed`（`Scan job cancelled during server shutdown.`）にする。Windows の `terminate` は強制終了で、CLI の `finally` は動かない（ジョブはこの条件付きの更新で片づく。未保存のスキャン結果は失われるが、保存済みのデータは残る）。実際のプロセスでの停止の挙動は、Windows でのテスト（CLI の代わりのスクリプトを `terminate` する）で確かめたのみで、実ブラウザでのスキャン中の停止は確かめていない。
- **時間切れの処理**: ジョブの一覧（`GET /api/profiles/{profile}/scans`）と取得（`GET /api/scans/{job_id}`）は、返す前に `fail_stale_jobs`（`to_thread`）で、全プロファイルの時間切れのジョブを `failed` にする。止まったジョブが `running` のまま画面に出ない。
- **取り消し（`POST /api/scans/{job_id}/cancel`）**: `cancel_job` を呼ぶだけで、持ち主の CLI の終了は待たない。成功は `200 {job}`、ジョブが無ければ `404 job_not_found`、すでに終わっていれば `409 job_not_cancellable`。持ち主の CLI は、次の時刻の更新（最大30秒後）で気づき、結果を保存せず、メールを送らずに、終了コード 83 で終わる。応答の `job.status` は `cancelled`。画面は、実行中（`running` / `queued`）のジョブのカードに「取り消し」を出し、押すとこの API を呼んで一覧を読み直す（3.13）。
- ジョブ登録後のタスク開始等で失敗した場合は、`except Exception` で直ちに `finish_job(status="failed")` を呼び、`running` 状態で取り残されるのを防ぐ。

#### 設定の取得・保存（`_handle_get_config` / `_handle_patch_config` / `_handle_put_config`）

- 3つとも、最初に `import_config_file_once` で、プロファイルの `config.yaml` を一度だけ取り込む。読めないファイルは警告ログにとどめ、取得・保存は続ける（スキャン開始だけを断る）。共通の設定は `<base_dir>/users/config.yaml` を毎回読む。`config.yaml` は書かない。
- 成功の応答（GET・PATCH・PUT）は `{profile, source, config, sections}`。`config` は出どころが `default` でない節の「節 → 項目」、`sections` は `{節: {source, revision}}`（`revision` は、行が無ければ null）、`source` は全体の出どころ（3.11 の `get_profile_config`）。
- **PATCH の本文**: `{"sections": {"<節>": {"revision": 整数|null, "value": 辞書|null}, ...}}`。`sections` が空・オブジェクトでない（`400 invalid_payload`）、許可していない節（`400 unsupported_config_section`）、`revision` か `value` の欠落（`400 invalid_section_payload`）、`revision` が整数でも null でもない（真偽値を含む。`400 invalid_revision`）、`value` が辞書でも null でもない（`400 invalid_section_type`）、値の検査の失敗（`400 invalid_config_value`、`details` に理由の一覧）では、何も保存しない。版番号が1つでも違えば、何も保存せずに `409 {"error": "revision_conflict", "profile", "sections": {節: {value, source, revision}}}`（衝突した節の今の状態）を返す。
- **PUT（非推奨）**: 互換のため残し、画面が PATCH に移る次の変更で削除する。本文は `{config}` または直下のオブジェクト。古い画面が送る `screenshot.temporary_dir` などの廃止した項目を取り除いてから、各節を今効いている値と比べ、違う節だけを、版番号を確かめずに書く。許可していない節・辞書でない節・値の検査の失敗は 400。

#### ログ末尾読取（`_read_log_tail`）と静的SPA配信（`_make_static_handler`）

- **ログ一覧・末尾読取**: `/api/logs` は `log/*.log` を更新日時降順で最大 50 件返す。`/api/logs/{filename}?tail=N`（`N` は `1..2000` にクランプ、既定 `200`）は `collections.deque(maxlen=tail_count)` で1パス走査し、メモリ消費を末尾行数分に抑えながら末尾行リストと `total_lines` を返す。
- **SPA 静的ハンドラ**: `web/dist/index.html` が存在する場合のみ `GET /{tail:.*}` ルートを登録する。`/api` で始まる未定義パスは `404 not_found`。`assets/` 配下の実在ファイルには `Cache-Control: public, max-age=31536000, immutable`、未存在時は `404`。その他の静的ファイルは `Cache-Control: no-cache`。パスが存在しない SPA ルートは `index.html` を `Cache-Control: no-cache` および `X-Content-Type-Options: nosniff` 付きで返す。

#### REST API エンドポイント契約一覧（閉域管理UI向け）

| メソッド・パス                                                                                                                                                        |                           認証                           | 主なリクエスト / クエリ                    | 正常応答                                             | 主なエラー応答             | 処理概要                                                               |
| :-------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------: | :----------------------------------------- | :--------------------------------------------------- | :------------------------- | :--------------------------------------------------------------------- |
| `GET /api/health`                                                                                                                                                     |                           不要                           | なし                                       | `200 {status, auth_configured, relay_enabled}`       | -                          | ヘルスチェック、認証構成有無、リレープロキシ有効有無の返却             |
| `POST /api/auth/login`                                                                                                                                                |                           不要                           | JSON `{password}`                          | `200 {token, token_type, expires_at}`                | `400`, `401`, `429`        | パスワード検証・署名トークン発行（レート制限付）                       |
| `GET /api/auth/me`                                                                                                                                                    |                           必須                           | Bearer トークン                            | `200 {subject}`                                      | `401`                      | 現在の認証主体確認                                                     |
| `GET /api/profiles`                                                                                                                                                   |                           必須                           | なし                                       | `200 {profiles}`                                     | `401`                      | `users/` 配下の有効プロファイル名一覧取得                              |
| `GET /api/profiles/{profile}/urls`                                                                                                                                    |                           必須                           | パス `profile`                             | `200 {profile, urls}`                                | `401`, `404`               | 旧 cheacker_url.json を一度だけ取り込んだ後、DB から URL 一覧返却（読めないファイルは警告のみ）                                |
| `POST /api/profiles/{profile}/urls`                                                                                                                                   |                           必須                           | JSON `{url}`                               | `201 {profile, item}`                                | `400`, `401`, `404`, `409` | URL 検証・DB 追加                        |
| `DELETE /api/profiles/{profile}/urls`                                                                                                                                 |                           必須                           | クエリ `url`                               | `200 {deleted, url}`                                 | `400`, `401`, `404`        | DB 削除                                  |
| `GET /api/profiles/{profile}/config` | 必須 | パス `profile` | `200 {profile, source, config, sections}` | `401`, `404` | プロファイルの `config.yaml` を一度だけ取り込んだ後、節ごとに解決して返す（読めないファイルは警告のみ） |
| `PATCH /api/profiles/{profile}/config` | 必須 | JSON `{sections: {節: {revision, value}}}` | `200 {profile, source, config, sections}` | `400`, `401`, `404`, `409` | 変えた節だけを、版番号を確かめて保存する（1つでも違えば何も保存せず 409 `revision_conflict`）。`value` の null は共通の設定に戻す |
| `PUT /api/profiles/{profile}/config`（非推奨） | 必須 | JSON `{config}`（または直下オブジェクト） | `200 {profile, source, config, sections}` | `400`, `401`, `404` | 互換用。今効いている値と違う節だけを、版番号を確かめずに DB へ保存する。画面側の次の変更で削除する |
| `GET /api/profiles/{profile}/images/{filename}`                                                                                                                       |                           必須                           | パス `profile`, `filename`                 | `200`（画像バイナリ）                                | `400`, `401`, `404`        | `users/<profile>/data/images/<filename>` 配信                          |
| `GET /api/profiles/{profile}/scans` | 必須 | パス `profile` | `200 {profile, jobs}` | `401`, `404` | プロファイル別スキャンジョブ履歴一覧（最大20件、降順）。返す前に、時間切れのジョブを `failed` にする |
| `POST /api/profiles/{profile}/scans` | 必須 | パス `profile` | `202 {job}` | `401`, `404`, `409`, `500` | 旧ファイル（`cheacker_url.json`、`config.yaml`）の取り込み確認（読めなければ 409 `url_file_unreadable` / `config_file_unreadable`）・二重起動排他（時間切れのジョブは先に `failed` にする）・非同期スキャン起動（登録したジョブを CLI が引き継ぎ、スキャン結果を DB へ直接書く） |
| `GET /api/scans/{job_id}` | 必須 | パス `job_id` | `200 {job}` | `401`, `404` | 単一スキャンジョブ状態取得。返す前に、時間切れのジョブを `failed` にする |
| `POST /api/scans/{job_id}/cancel` | 必須 | パス `job_id` | `200 {job}` | `401`, `404 job_not_found`, `409 job_not_cancellable` | 未終了のジョブを `cancelled` にする（DB の更新だけ。持ち主の CLI は次の時刻の更新で気づいて終わる） |
| `GET /api/logs`                                                                                                                                                       |                           必須                           | なし                                       | `200 {logs}`                                         | `401`                      | `log/*.log` メタ情報一覧（最新 50 件）                                 |
| `GET /api/logs/{filename}`                                                                                                                                            |                           必須                           | パス `filename`, クエリ `tail`（既定 200） | `200 {name, lines, total_lines}`                     | `400`, `401`, `404`        | ログ末尾行（1〜2000 行）と総行数を返却                                 |
| `POST /api/relay-store/*`（7ルート: `rooms/create`, `rooms/get`, `control-responses/get`, `control/commit`, `events/append`, `leases/expired`, `leases/next-expiry`） |                           必須                           | JSON ペイロード（`room`・CAS入力等）       | `200` JSON（各ストア操作結果）                       | `400`, `401`               | `@wcm/relay-server` の `HttpRelayStore` 向け SQLite 永続化ブリッジ     |
| `* /relay`・`/relay/{tail:.*}`（`relay_upstream_url` 指定時のみ有効）                                                                                                 | 必須（SSE の `GET .../notifications` は `?token=` も可） | `@csu/transport-http` 準拠リクエスト       | 上流応答（SSE は非バッファリング逐次ストリーミング） | `401`, `404`, `502`        | Node `@wcm/relay-server` への同一オリジンリバースプロキシ              |

### 3.13 Web管理フロントエンド・リレーワークスペース（F-017、`web/`）

`web/package.json` は npm workspaces（`packages/*`、`apps/*`）として構成され、`libs/control-sync-ui`（`@csu/core`、`@csu/storage-indexeddb`、`@csu/transport-http`、`@csu/relay`）を参照し、Vite で `web/dist/`、TypeScript で各ワークスペースの `dist/` へビルド出力する。

| ワークスペース                                | 役割・主要モジュール          | 制御仕様                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| :-------------------------------------------- | :---------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `web/packages/ops-ui-kit` (`@ops-ui/kit`)     | 汎用運用UIキット              | ・`OpsApiClient`: Bearer 自動付与、401 時トークン破棄（`createLocalTokenStore`）と再認証コールバック、`fetchObjectUrl` による認証付き画像 Blob 取得<br>・`AuthGate`: `/api/health` による認証有無と `relay_enabled` 判定、パスワード/API トークン切替ログイン<br>・`AppShell`: サイドナビ・プロファイルヘッダ領域・ログアウト・テーマ切替<br>・`DataListView` / `CardGridView` / `JobRunnerPanel` / `SchemaConfigEditor` / `LogTailViewer` / `AuthImage` / `ImageLightboxModal`: 一覧検索（表形式、または最大列数を指定するカードグリッド。カードグリッドは開閉式の検索パネルと、カードのクリックで開く詳細ドロワーを持ち、パネルの開閉状態を任意で `localStorage` に保存する）、ジョブ起動と実行中自動ポーリング（既定 `pollIntervalMs=2000`）および 409 競合メッセージ表示（実行中を表す `scan_already_running` だけ固定文にし、それ以外の 409 はサーバーの説明を表示する）、実行中ジョブの取り消し（`onCancel` を渡したときだけ「取り消し」を出す。`cancelled` のジョブは、失敗とは別に、情報色のバッジと「取り消されました」で表示する）、スキーマ駆動設定編集、ログ末尾フィルタ表示、認証画像拡大<br>・`useControlSync` + `SyncStatusPill`: `relayUrl` 有効時のみ IndexedDB（`IndexedDbStoragePort`）と HTTP トランスポート（`HttpTransport`）で `SyncEngine` を起動し、未指定時は `Sync: API直結` 表示で単体動作 |
| `web/apps/web-cheacker` (`@wcm/web-cheacker`) | Web更新チェッカー専用管理画面 | ・`App.tsx` (`WebCheackerConsole`, `resolveRelayUrl`): `VITE_RELAY_URL` 指定時はそちらを優先し、未指定でも `/api/health` の `relay_enabled === true` なら `/relay` へ自動接続する。4画面（監視URL一覧（`CardGridView` による最大4列のカード表示。URL の追加は検索パネルの中、削除は詳細ドロワーで行う）、スキャン実行・履歴、設定 `config.yaml`、ログ閲覧）、スクリーンショット拡大モーダルを提供<br>・`api/webCheackerApi.ts` (`WebCheackerApi`): 3.12 の各 REST エンドポイント呼び出しを型定義とともにカプセル化。設定の保存は `patchConfig`（PATCH）で、409 `revision_conflict` は `ConfigRevisionConflictError` に変えて投げる。スキャンの取り消しは `cancelScan`（`POST /api/scans/{job_id}/cancel`。ジョブ ID は URL エンコードして送る）<br>・`configPatch.ts` (`buildSectionPatches`): エディタの下書きをサーバーの値と比べ、変えた節だけを、読み込んだ版番号（`sections[節].revision`、行が無ければ null）つきの PATCH 本文にする。変更がなければ送らない<br>・`schema/configSchema.ts` (`WEB_CHEACKER_CONFIG_SCHEMA`): `scan`、`notification`、`screenshot` 各セクションの入力制約と既定値スキーマを定義                                                                                                                                                                                                                                                                                                                                                                                     |
| `web/apps/relay-server` (`@wcm/relay-server`) | `@csu/relay` 実行サーバー     | ・`HttpRelayStore`: `RelayStorePort` を実装し、Python `/api/relay-store/*` を経由して SQLite（WAL + `BEGIN IMMEDIATE`）へ永続化<br>・`createAutoCreateRelayTarget`: 認可・Envelope 検証後の `ROOM_NOT_FOUND` のみを契機に初回アクセスルームを SQLite へ自動生成<br>・`createPythonAuthenticator`: 着信リクエストの Bearer / `?token=` を Python `GET /api/auth/me` で検証<br>・`cli.ts`: `WCM_API_BASE_URL`、`WCM_AUTH_TOKEN`、`WCM_RELAY_HOST`（既定 `127.0.0.1`）、`WCM_RELAY_PORT`（既定 `8787`）で待ち受け                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |

### 3.14 管理用 CLI（F-018、`src/storage/admin_cli.py`）

Web API なしで、URL、設定、ジョブ、DB の移行、前の版へ戻すための書き出しと取り込み直しを行う運用者向けの入口（ADR-004 2.4、#117 D-7）。スキャンの CLI（3.1）とは別の入口で、`User` は使わない（ディレクトリを作るため）。データの読み書きは、すべて `SQLiteStateStore`（3.11）を通す。

- **起動**: プロジェクトのルートで `PYTHONPATH=src python -m storage.admin_cli <コマンド>`。ラッパーは `scripts/admin.sh` と `scripts/admin.bat`（どちらも `_launcher.py` の `admin` を通し、`.env` などの環境ファイルを読む）。
- **全体の引数**: `--db`（DB のパス。省略時は環境変数 `WCM_DB_PATH`、なければ `<--base-dir>/data/web_cheacker.db`）、`--base-dir`（`users/` を探すルート。既定 `.`）。コマンドの前に置く。
- **プロファイル**: プロファイルを使うコマンドは `--profile`（`-p`）が必須で、`validate_profile_name`（`^[A-Za-z0-9_-]{1,64}$`、予約名 `sample` は不可）で検査する。不正なら DB を開かずに終了コード 84。
- **DB が無いとき**: スキャンの CLI・正本サーバーと同じく、`SQLiteStateStore` が新しい DB を作る。誤った `--db` に気づけるよう、作ったことを標準エラーへ知らせる（`migrate` を除く）。DB のスキーマの版が古ければ終了コード 78、互換でなければ 79（3.11）。
- **旧ファイルの取り込み**: `url` と `config` の各コマンドは、実行の前に `users/<プロファイル>/cheacker_url.json` と `config.yaml` を一度だけ取り込む（Web API と同じ。読めなければ終了コード 81）。`profile delete-data`、`export`、`import` は、自動では取り込まない。

| コマンド                             | 契約                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | 終了コード（成功は 0）                     |
| :----------------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :----------------------------------------- |
| `url list [--json]`                  | プロファイルの URL を `id`、URL、`run_code` の順に、登録順で表示する。`--json` は `list_urls` の内容をそのまま出す。プロファイルのディレクトリがなければ失敗する（Web API の 404 と同じ）                                                                                                                                                                                                                                                                                                                                                        | 85                                         |
| `url add <url>`                      | `add_url`。前後の空白を除き、`http` / `https` と制御文字を検査する。プロファイルのディレクトリが必要                                                                                                                                                                                                                                                                                                                                                                                                                                             | 84（不正な URL）、85、86（重複）           |
| `url delete <url>`                   | `delete_url`。登録のない URL は何も変えずに失敗する                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | 85                                         |
| `config show [--section S] [--json]` | 節ごとに、出どころ（`profile` / `common` / `default`）、版番号、有効な値（一元定義の既定値を、解決した値で上書きして、すべての項目を出す）を表示する                                                                                                                                                                                                                                                                                                                                                                                             | 84（許可しない節）、85                     |
| `config set <節>.<項目>=<値>...`     | 値を一元定義の型（`boolean` は `true` / `false`、`integer`、`number`、`string`）に読み、`update_config_items` で保存する。1つの `BEGIN IMMEDIATE` の中で、今効いている節の値（既定値で補う）に重ね、変えた節だけ、通し番号から新しい版番号を振って書く。形式の誤り、重複した項目、一元定義に合わない値（範囲・選択肢・型・知らない節と項目）は、何も書かずに失敗する                                                                                                                                                                             | 84、85                                     |
| `config reset [--section S]`         | `reset_config_sections`。値を持つ節の行を、消さずに値 NULL にして、新しい版番号を振る（共通の設定 `users/config.yaml`、なければ既定値に戻る）。すでに共通の設定を使っている節は変えない                                                                                                                                                                                                                                                                                                                                                          | 84、85                                     |
| `profile delete-data [--yes]`        | プロファイルの DB のデータ（`urls`、`scan_jobs` の履歴、設定の値）の件数を示し、確認してから `delete_profile_data` で削除する。プロファイルのディレクトリがなくても動く。実行中のジョブがあれば何も変えずに断る。設定の節の行は残し、値を NULL にして新しい版番号を振る（版番号を巻き戻さない）。取り込みの記録（`url_imports`、`config_imports`）は残す。データがなければ確認せずに終わる。ディレクトリに取り込んでいない旧ファイルが残っていれば警告する                                                                                       | 82、84、87                                 |
| `job list [--profile P] [--limit N]` | ジョブの履歴を新しい順に、ID、プロファイル、状態、起動元、開始時刻で表示する（取り消す ID を知るため）                                                                                                                                                                                                                                                                                                                                                                                                                                           | 84                                         |
| `job cancel <job_id>`                | `cancel_job`。未終了のジョブだけを `cancelled` にする。持ち主の CLI は次の `touch_job` で気づき、終了コード 83 で終わる（3.1）                                                                                                                                                                                                                                                                                                                                                                                                                      | 85（存在しない、またはすでに終了している） |
| `migrate [引数...]`                  | `migrate_cli.main` を呼ぶ。`migrate` の後ろの引数は、そのまま渡す（`--dry-run`、`--confirm-fail-running-jobs` など）。`--db` と `--base-dir` がなければ、この CLI の値を補う                                                                                                                                                                                                                                                                                                                                                                     | `migrate_cli` の終了コード（0、1、78〜81） |
| `export <出力先> [--force]`          | `cheacker_url.json`（`urls` の各行の `url`、`run_code`、`result_vl`、`updated_datetime`、`full_scan_datetime`、`css_selector_list`、`web_page_type`、`image_filename`）と、すべての節の有効な値を書いた `config.yaml` を、出力先（なければ作る）へ書く。UTF-8、LF、一時ファイルからの原子置換。形式は WCM-DS-001 §11.5。プロファイルのディレクトリに、取り込んでいない `config.yaml` または `cheacker_url.json`（`.imported` の付かないもの）が残っていれば、DB と食い違うため断る。出力先に同名のファイルがあれば、`--force` がない限り断る     | 84、86                                     |
| `import [--yes]`                     | プロファイルのディレクトリの `cheacker_url.json` と `config.yaml` で、DB のデータを置き換える（取り込み直し）。ファイルを読み、件数を示して確認してから、`replace_profile_data` で行う。どちらか1つだけでもよい（なければ、その種類は変えない）。置き換える前に、`sqlite3.Connection.backup` で DB のバックアップを取る（`<DB>.bak-<日時>`、DB と同じディレクトリ）。バックアップは、書き込みのロックを取り、実行中のジョブがないことを確かめたあとで取る。置き換えたあと、取り込んだファイルを `.imported` へ改名する（同名があれば上書きする） | 81、82、85、87                             |

- **`import` の置き換え**: `replace_profile_data` は、1つの `BEGIN IMMEDIATE` の中で、実行中のジョブがなく（時間切れのジョブは先に `failed`）、`before_write`（バックアップ）が成功したあとで書く。`cheacker_url.json` は、プロファイルの `urls` をすべて消して入れ直す（不正な URL・重複は読み飛ばす）。`config.yaml` は、許可するすべての節の行を書く（ファイルにある節はそのまま、ない節は WCM-DS-001 §6 の既定値）。節ごとに通し番号から新しい版番号を振り、版番号を巻き戻さない。渡した種類の取り込みの記録（`url_imports`、`config_imports`）を上書きする。バックアップが失敗すれば、何も変えない。
- **確認のプロンプト**: `delete-data` と `import` は、`--yes`（`-y`）がなければ `[y/N]` で確認する。`y` または `yes`（大文字小文字を問わない）以外、入力の終わり（EOF）を含めて、承認しない。承認されなければ、DB・ファイル・バックアップを何も変えずに終了コード 87 で終わる。
- **終了コード**: 78〜83 はスキャンの CLI と同じ意味で再利用し、84〜87 を足す（3.1）。引数の誤りは argparse の終了コード 2。DB の操作の失敗（`sqlite3.Error`）は 1。

---

## 4. DTO

### 4.1 DOMTreeSt（抽出結果・DOMノード）

モジュール間（`make_tree` → `scorer` → `core` → `web-cheackerV3`）で受け渡す。永続化は `to_dict()` の一部のみ（WCM-DS-001 §5）。

| フィールド                         | 型                   | 内容・制約                                                                                       |
| :--------------------------------- | :------------------- | :----------------------------------------------------------------------------------------------- |
| `tag`、`id`、`attributes`          | 文字列、文字列、辞書 | 要素名（小文字）、ID、全属性                                                                     |
| `children`                         | `DOMTreeSt` のリスト | 直接の子要素のうち、描画されているもの                                                           |
| `rect`                             | `BoundingBox`        | ビューポート相対の位置とサイズ（ピクセル）                                                       |
| `depth`                            | 整数                 | ルートを1とする深さ                                                                              |
| `text`                             | 文字列               | `innerText` の前後空白除去済み                                                                   |
| `score`                            | 小数                 | 直近のスコアリング結果（段階により意味が変わる）                                                 |
| `css_selector`                     | 文字列               | 最も具体的な単一セレクタ（IDがあれば `tag#id`、なければ `tag.class...`）。識別子はエスケープ済み |
| `css_selector_list`                | 文字列のリスト       | 代替セレクタ。Quickの試行順                                                                      |
| `links`                            | 文字列のリスト       | 配下の `a` の `href` を昇順に並べたもの。ハッシュ計算の入力                                      |
| `chk_url`                          | 文字列               | 現在は使われていない                                                                             |
| `url`                              | 文字列               | 抽出元URL。`to_dict` に含まれない                                                                |
| `web_type`                         | 文字列               | `plane`、`page_changer`、`not_quickscan` のいずれか                                              |
| `result_count`、`result_items`     | 整数、リスト         | 品質評価で設定                                                                                   |
| `relevance_score` ほか品質評価項目 | 小数、文字列         | `avg_relevance`、`relevance_variance`、`max_relevance`、`sqs_score`、`quality_category`          |
| `is_empty_result`                  | 真偽                 | 「結果なし」と判定されたときに真                                                                 |

### 4.2 その他の受け渡し値

| 名称          | 型・内容                                                                         |
| :------------ | :------------------------------------------------------------------------------- |
| `BoundingBox` | `x`、`y`、`width`、`height`（小数）                                              |
| エラー一覧    | リスト。要素は `[URL, メッセージ]`、または例外時の `[URL, 例外, 該当行, 行番号]` |
| 画像一覧      | 入力URL一覧と同順の、ファイルパス（文字列）または `None` のリスト                |
| 設定（辞書）  | `scan`、`notification`、`screenshot` のうち、出どころが `default` でない節（3.2）。既定値は WCM-DS-001 §6 |

### 4.3 Web API・SQLite ストア DTO

`SQLiteStateStore` と `web_api.server` およびフロントエンド（`WebCheackerApi` / `@ops-ui/kit`）間で受け渡す論理データ表現。物理テーブル定義は WCM-DS-001 §11 を正本とする。

| DTO名                                           | 主なフィールド                                                                                                                                                                        | 備考                                                      |
| :---------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | :-------------------------------------------------------- |
| URLレコード（`WatchedUrlRecord`）               | `id`, `profile`, `url`, `run_code`, `result_vl`, `updated_datetime`, `full_scan_datetime`, `css_selector_list`（文字列配列）, `web_page_type`, `image_filename`, `created_at`         | DB の `css_selector_list` JSON 文字列を配列へ復号して返却 |
| スキャンジョブ（`OpsJob`） | `id`（UUID v4）, `profile`, `status`（`queued` / `running` / `succeeded` / `failed` / `cancelled`）, `trigger_source`（`web` / `cli`）, `started_at`, `heartbeat_at`（NULL を許す）, `finished_at`, `exit_code`, `error_message`, `summary`（辞書） | `summary_json` を辞書へ復号して返却 |
| プロファイル設定応答（`ProfileConfigResponse`） | `profile`, `source`（`profile` / `common` / `default`）, `config`（辞書）, `sections`（`{節: {source, revision}}`） | `mail.yaml` の項目は一切含まない。PATCH の衝突（409）は `error: "revision_conflict"`, `profile`, `sections`（`{節: {value, source, revision}}`） |
| 設定の保存要求（PATCH の本文） | `sections`（`{節: {revision: 整数または null, value: 辞書または null}}`） | `revision` は表示中の版番号（行が無ければ null）。`value` の null は共通の設定に戻す |
| ログ末尾応答（`LogTailResponse`）               | `name`, `lines`（文字列配列）, `total_lines`（整数）                                                                                                                                  | `tail` パラメータ範囲は `1..2000`                         |

---

## 5. 状態遷移

URL1件の状態（`urls` の1行）は、保存値の組み合わせで次のように遷移する。保存値は WCM-DS-001 を正本とする。

```mermaid
stateDiagram-v2
    [*] --> 未取得: URLのみ登録
    未取得 --> Quick可能: 初回のFull成功（セレクタ・種別を保存）
    未取得 --> 未取得: Full失敗（clear_scan_data）
    Quick可能 --> Quick可能: Quick成功（経過日数4日未満）
    Quick可能 --> Full再実施: 経過日数4日以上 / Quick失敗 / page_changer
    Full再実施 --> Quick可能: Full成功
    Full再実施 --> 未取得: Full失敗または結果なし（clear_scan_data）
    Quick可能 --> 未取得: 結果なしページ検出（clear_scan_data）
```

「未取得」は、セレクタ一覧と `full_scan_datetime` が空の状態であり、`result_vl` は直前の値を保持する。「Full再実施」からのFull成功やQuick成功でハッシュが変わらなかった場合も、セレクタ一覧・種別・URLは最新の抽出結果へ更新される（3.3 規則5）。

スキャンジョブ（`scan_jobs`）の状態は次のように遷移する。ジョブはスキャンの CLI が持つ。直接起動した CLI は自分で `running` として登録し、Web API から起動したスキャンは、サーバーが `running` として登録して CLI が引き継ぐ。終了状態は `succeeded`（成功）、`failed`（失敗。CLI の例外、強制終了、時間切れ、サーバーの停止）、`cancelled`（運用者・利用者の操作による取り消し）の3つで、`cancelled` は `failed` で上書きされない（時間切れの処理も、条件付きの更新も、未終了のジョブにだけ働くため）。スキーマ上 `queued` も未終了の判定（`status IN ('queued', 'running')`）の対象だが、現行の `try_create_running_job` は直接 `running` で作成する。

```mermaid
stateDiagram-v2
    [*] --> running: try_create_running_job（Web API の POST /api/profiles/profile/scans、または CLI の直接起動）
    running --> succeeded: CLI が正常に終了（finish_job_if_running）
    running --> failed: CLI が例外・中断で終了（finish_job_if_running）
    running --> failed: CLI が終えずに終了（サーバーが条件付きで failed）
    running --> failed: サーバーの停止（CancelledError、サーバーが条件付きで failed）
    running --> failed: 時間切れ（180 秒更新なし。登録時と一覧・取得の前に fail_stale_jobs）
    running --> cancelled: 取り消し（POST /api/scans/job_id/cancel、管理用 CLI の job cancel）
    succeeded --> [*]
    failed --> [*]
    cancelled --> [*]
```

---

## 6. エラー処理一覧

| 事象                                       | 検出箇所                                       | 処理                                                                                      | 利用者への伝達                   |
| :----------------------------------------- | :--------------------------------------------- | :---------------------------------------------------------------------------------------- | :------------------------------- |
| メール通知有効時に `mail.yaml` が無い      | `User`                                         | 例外で起動失敗                                                                            | コンソール                       |
| プロファイルの `config.yaml` が読めない（取り込み元） | `import_config_file_once` | `ConfigFileUnreadableError`。ファイルも DB も変えない。CLI は終了コード 81 で終了し、Web のスキャン開始は `409 config_file_unreadable`（ファイルのパスは応答に含めない）。設定の取得・保存は警告ログにとどめて使える | コンソール、HTTP 応答 |
| 共通の `users/config.yaml` が読めない | `get_profile_config` ほか | 共通の設定が無いものとして解決する | ログ |
| robots.txt が拒否                          | Full、Quick、撮影                              | `None`（撮影はURLごとに `None`）                                                          | ログ（Fullはエラー一覧にも追加） |
| ページ取得のタイムアウト・Playwrightエラー | `setup_page`、Full、Quick                      | リソース解放後に `None`                                                                   | ログ、エラー一覧                 |
| メインコンテンツ候補なし                   | Full                                           | `None`                                                                                    | エラー一覧                       |
| 結果なしページ                             | 3.3                                            | `clear_scan_data`                                                                         | エラー一覧                       |
| 想定外の例外                               | `process_url_async`                            | スタックトレース記録、エラー一覧へ追加し、次のURLへ                                       | ログ、エラー一覧                 |
| 処理時間超過                               | `process_url_async`                            | 記録のみ                                                                                  | エラー一覧                       |
| 撮影失敗                                   | `save_screenshot`                              | 3回再試行後 `None`。通知本文は「スクリーンショット取得失敗」と表示                        | メール本文                       |
| メール送信失敗                             | `send_email`                                   | 例外が伝播する。保存済みデータは失われない                                                | コンソール                       |
| 認証の環境変数が未設定                     | `create_app` / `main`                          | `ValueError` または引数エラーで起動拒否                                                   | コンソール                       |
| 旧 `cheacker_url.json` が読めない | `import_url_file_once` | `UrlFileUnreadableError`。ファイルも DB も変えない。CLI は終了コード 81 で終了し、Web のスキャン開始は `409 url_file_unreadable`（ファイルのパスは応答に含めない）。一覧・追加・削除は警告ログにとどめて使える | コンソール、HTTP 応答 |
| DB のスキーマの版が古い                    | `ensure_database`（`SQLiteStateStore`）        | `SchemaMigrationRequiredError`。DB は変えず、移行のコマンドを案内して終了コード 78 で終了 | コンソール                       |
| DB が互換でない・互換の印がない            | `ensure_database` / `migrate_database`         | `SchemaIncompatibleError`。終了コード 79。バックアップを戻すか新しい版を使うよう案内      | コンソール                       |
| 移行の前に、運用者の確認が要る未終了のスキャンジョブがある（版 0 の DB の未終了のすべて、版 1〜3 の DB の同じプロファイルで重なっている分） | `migrate_database` | `MigrationBlockedError`。DB・バックアップは変えず、終了コード 80。確認フラグで再実行（重なりは、プロファイルごとに最も新しい1件を残して `failed`） | コンソール |
| 未認証・無効トークンアクセス               | `_auth_middleware`                             | `401 unauthorized` 返却                                                                   | HTTP 応答、UI ログイン画面遷移   |
| ログイン失敗連続（レート制限超過）         | `_LoginRateLimiter`                            | 失敗時は遅延後に `401`、上限超過時は `429 Retry-After` 返却                               | HTTP 応答、UI エラー表示         |
| 同一プロファイルのスキャン二重起動 | `try_create_running_job` | `ScanAlreadyRunningError`。Web は `409 scan_already_running`（ジョブの ID を含む）、CLI は実行中のジョブの ID を表示して終了コード 82。時間切れのジョブは、先に `failed` にして引き継ぐ | HTTP 応答、UI 競合メッセージ、コンソール |
| 不正URL / 重複URL                          | `validate_http_url` / `add_url`                | `400 invalid_url` / `409 duplicate_url` 返却                                              | HTTP 応答、UI エラー表示         |
| 不正プロファイル名・パストラバーサル       | `_resolve_profile_dir` / `_resolve_safe_child` | `404 profile_not_found` / `400 invalid_filename` 返却                                     | HTTP 応答                        |
| 許可外の設定の節の指定 | `_handle_patch_config` / `_handle_put_config` | `400 unsupported_config_section` 返却 | HTTP 応答 |
| 設定の値の検査の失敗・本文の不備 | `_handle_patch_config` / `_handle_put_config` | `400 invalid_config_value` ほか（3.12）。何も保存しない | HTTP 応答 |
| 設定の版番号の衝突 | `save_profile_config` | `ConfigRevisionConflictError` を捕捉し `409 revision_conflict`（衝突した節の今の値・出どころ・版番号）。何も保存しない | HTTP 応答、UI 競合メッセージ |
| ジョブの時間切れ（持ち主の CLI が止まった、強制終了された） | `try_create_running_job` / `fail_stale_jobs`（ジョブの一覧・取得の前） | `COALESCE(heartbeat_at, started_at)` が180秒より古い未終了のジョブを、条件付きで `failed`（`Scan job timed out: no heartbeat from the scan process.`）にする。起動時の一括 `failed` はしない | ジョブ履歴画面 |
| CLI がジョブを失った（取り消し・時間切れ） | `JobHeartbeat`（`touch_job` が False）、`update_scan_results`（`JobLostError`）、メールの直前の `is_job_running` | スキャン結果を保存せず、メールを送らず、終了コード 83 で終わる（ジョブの記録は上書きしない）。メインのタスクの取り消しから30秒たっても終わらなければ、`os._exit(83)` | コンソール、ジョブ履歴画面 |
| CLI が `WCM_JOB_ID` のジョブを引き継げない（存在しない、別のプロファイル、`running` でない） | `adopt_job` | `JobNotOwnedError`。スキャンせず、終了コード 83 で終わる | コンソール |
| CLI が自分でジョブを終えられずに終了した | `_execute_scan_job` | runner のあと、まだ未終了のときだけ、条件付きで `failed`（`Scan process exited with code N.` または `Scan process exited without finishing the job.`） | ジョブ履歴画面 |
| 取り消し API の対象が無い・すでに終わっている | `_handle_cancel_scan` | `404 job_not_found` / `409 job_not_cancellable`。ジョブは変えない | HTTP 応答 |
| 管理用 CLI の入力が検査に合わない | `validate_profile_name`、`_parse_config_assignments`、`update_config_items`、`reset_config_sections`、`add_url` | 何も書かずに、終了コード 84 で終わる（不正なプロファイル名は DB を開く前） | コンソール |
| 管理用 CLI の対象が見つからない、またはジョブがすでに終わっている | `_require_profile_dir`、`delete_url`、`cancel_job`、`import` | 何も変えずに、終了コード 85 で終わる | コンソール |
| 管理用 CLI が、状態のため断った（URL の重複、取り込んでいない旧ファイルが残った `export`、書き出し先の同名のファイル） | `add_url`、`export` | 何も変えずに、終了コード 86 で終わる | コンソール |
| 管理用 CLI の確認のプロンプトで承認されない（`n`、空、EOF） | `profile delete-data`、`import` | DB・ファイル・バックアップを何も変えず、終了コード 87 で終わる | コンソール |
| 管理用 CLI の `delete-data` / `import` の対象に、未終了のジョブがある | `delete_profile_data`、`replace_profile_data` | `ScanAlreadyRunningError`。何も変えず、バックアップも取らず、実行中のジョブの ID を表示して終了コード 82 で終わる | コンソール |

---

## 7. 機能テスト要件

テストケースと結果は、テスト設計書および今後のテスト計画・結果報告書を正本とする。ここでは機能が保証すべき振る舞いのみを要件IDで定義する。

| 要件ID | 対象  | 保証する振る舞い                                                                                                                                                                                                                                                      |
| :----- | :---- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| TR-001 | F-002 | ユーザー設定は節ごとに、プロファイルの行（値が NULL でなければ）、共通、空設定の優先順で解決される |
| TR-002 | F-003 | ファイルが無い・不正でも、必須列を持つ空の状態で開始できる                                                                                                                                                                                                            |
| TR-003 | F-003 | 保存は一時ファイル経由で行われ、書き込み中の失敗で既存ファイルを壊さない                                                                                                                                                                                              |
| TR-004 | F-003 | `chk_diff` は `result_vl` が変化した行のURLだけを返す                                                                                                                                                                                                                 |
| TR-005 | F-003 | `clear_scan_data` はセレクタ一覧とFull日時のみを消去し、ハッシュを保持する                                                                                                                                                                                            |
| TR-006 | F-004 | セレクタ・種別・4日未満の条件を満たすときだけQuickを試み、失敗時はFullへ進む                                                                                                                                                                                          |
| TR-007 | F-004 | Full失敗・結果なし・例外のとき、他のURLの処理は継続される                                                                                                                                                                                                             |
| TR-008 | F-004 | 同じリンク集合ならハッシュ・状態は変化しない                                                                                                                                                                                                                          |
| TR-009 | F-005 | robots.txt が拒否するURLにアクセスしない（Full、Quick、撮影の各経路）                                                                                                                                                                                                 |
| TR-010 | F-005 | 保存するプライマリセレクタは、ページ内で複数ヒットする場合に一意なパスへ置換される                                                                                                                                                                                    |
| TR-011 | F-005 | 再評価ループは最大5回で終了する                                                                                                                                                                                                                                       |
| TR-012 | F-006 | `page_changer` 種別、またはセレクタ一覧が空のQuickは、Fullスキャンにフォールバックする                                                                                                                                                                                |
| TR-013 | F-006 | 最初に成功したセレクタが一覧の先頭へ移る                                                                                                                                                                                                                              |
| TR-014 | F-007 | 除外タグ・面積100px²未満の要素は候補にならない                                                                                                                                                                                                                        |
| TR-015 | F-007 | `<main>` および `id` に `main` を含む要素は第1段階で加点される                                                                                                                                                                                                        |
| TR-016 | F-008 | ページ番号付きURLは `page_changer`、それ以外は `plane` と判定される                                                                                                                                                                                                   |
| TR-017 | F-008 | 別ドメインのリンクは最新ページ候補から除外され、現在より大きい番号のときだけ次URLとなる                                                                                                                                                                               |
| TR-018 | F-008 | 最新ページへの追従は最大3回で終了する                                                                                                                                                                                                                                 |
| TR-019 | F-009 | robots.txt はオリジンごとに1回だけ取得され、取得失敗時は許可として扱われる                                                                                                                                                                                            |
| TR-020 | F-009 | 撮影結果は入力URLと同順で、失敗した要素は `None` になる                                                                                                                                                                                                               |
| TR-021 | F-010 | 結果なしキーワード・セレクタを検出するとき、結果なしページと判定される                                                                                                                                                                                                |
| TR-022 | F-010 | SQSは、重み・閾値に従って `Valid`、`Low Quality`、`Invalid/Empty` に分類される                                                                                                                                                                                        |
| TR-023 | F-010 | 追加依存が無い環境で `RelevanceScorer` を生成すると `ImportError` になる                                                                                                                                                                                              |
| TR-024 | F-012 | `notification.type` が `email` 以外なら、更新通知・エラー通知を送らない                                                                                                                                                                                               |
| TR-025 | F-012 | 通知本文のURL・文字列はエスケープされ、`http`/`https` 以外はリンク化されない                                                                                                                                                                                          |
| TR-026 | F-012 | 画像の `cid` が、HTML本文とメール添付で一致する                                                                                                                                                                                                                       |
| TR-027 | F-013 | `util_handle_path` は拡張子の有無でファイル・ディレクトリを作り分ける                                                                                                                                                                                                 |
| TR-028 | F-014 | `SQLiteStateStore` は空時のみ JSON から取込し、Web 更新後は旧ファイルを書き出さない                                                                                                                                                     |
| TR-029 | F-014 | `try_create_running_job` は `BEGIN IMMEDIATE` により同一プロファイルの同時実行を防ぎ、このプロファイルの時間切れのジョブを先に `failed` にして引き継ぐ。起動時に未終了のジョブをまとめて `failed` にする処理（`fail_interrupted_jobs`）は無い |
| TR-030 | F-015 | `AuthConfig` は PBKDF2-HMAC-SHA256 パスワード検証と HMAC-SHA256 署名付きステートレストークンの有効期限・改ざん検証を行う                                                                                                                                              |
| TR-031 | F-016 | `create_app` は認証未設定時に常に起動拒否し、無認証オプション（`--allow-insecure-local`）を受け付けない                                                                                                                                                               |
| TR-032 | F-016 | 公開ルート以外の `/api/*` は有効な Bearer トークン無しで `401` を返し、ログイン連続失敗時は `429 Retry-After` を返す                                                                                                                                                  |
| TR-033 | F-016 | プロファイル名検証・ファイル名検証・`is_relative_to` によりパストラバーサルと `sample` 参照・`mail.yaml` 露出を防止する                                                                                                                                               |
| TR-034 | F-016 | スキャンの CLI がスキャン結果を DB へ行ごとに書き、スキャン中に追加された URL は残り、削除された URL は戻らず、ログ末尾取得・SPA 静的配信（`Cache-Control` / `X-Content-Type-Options: nosniff`）が仕様どおり動作する                                                                                                        |
| TR-035 | F-017 | `@ops-ui/kit` と `@wcm/web-cheacker` は認証ゲート、409 重複エラー表示、設定編集、画像認証取得、`VITE_RELAY_URL` 有無に応じたリレー連携を切り替える。設定の保存は、変えた節だけを版番号つきの PATCH で送り、409 のときは最新を読み直して再保存を促す |
| TR-036 | F-014 | `SQLiteStateStore` は、スキーマの版を確認してから開く。新しい DB は最新の形で1回だけ作り、古い DB は変えずに止め、互換の印が上回る DB と `schema_meta` のない版付きの DB は断り、互換の印がコードの版以下の新しい DB は開く                                           |
| TR-037 | F-014 | 移行は、バックアップを取ってから流し、失敗しても DB を移行前のまま残す。ドライランは DB・バックアップ・ファイルを変えない。未終了のジョブがあるときは確認フラグがなければ止まり、互換の印は上がるだけで下がらない。知らない表・列を足した DB でも、主な読み書きが動く |
| TR-038 | F-003、F-014 | 旧 `cheacker_url.json` はプロファイルごとに一度だけ取り込み、取り込んだあとは読まない。読めないファイルは取り込まず、そのプロファイルのスキャンを断る。スキャンの CLI は、変わった行のスキャン結果の項目だけを URL の行ごとに書き、スキャン中に追加された URL は残り、削除された URL は戻らない |
| TR-039 | F-002、F-014 | プロファイルの `config.yaml` はプロファイルごとに一度だけ取り込み、効いている値を変えない（ファイルにない節と空のファイルは既定値で作る）。許可していない節・廃止した項目は捨て、範囲外の値は警告だけで取り込む。読めないファイルは記録も名前の変更もせず、そのプロファイルのスキャンを断る（終了コード 81、409 `config_file_unreadable`） |
| TR-040 | F-014、F-016 | 設定の保存は、1つのトランザクションで全節の版番号を確かめ、1つでも違えば何も保存せず 409 を返す。null は行を残して共通の設定に戻し、版番号は DB 全体で1つの通し番号から振られ、使い回されない |
| TR-041 | F-002、F-016 | 許可する節、値の型・範囲・選択肢、プロファイル名の検査は、一元定義（`config/config_schema.json`）を通して正本サーバーと CLI で共有され、一元定義の既定値は WCM-DS-001 §6 と一致する |
| TR-042 | F-014 | スキーマの版 3 は、版 2 の DB から移行でき、互換の印を 3 に上げるため、版 2 のコードは開かない。移行コマンドは `users/*/config.yaml` を一度だけ取り込み、読めないファイルがあれば終了コード 81 で終わる |
| TR-043 | F-001、F-014 | スキャンの CLI は、直接起動すると `cli` としてジョブを登録し、`WCM_JOB_ID` があればそのジョブを引き継ぐ。すでに実行中なら実行中のジョブの ID を示して終了コード 82、引き継げなければ終了コード 83 で、スキャンせずに終わる。ジョブは、成功・失敗・例外・中断のいずれでも、CLI 自身が `finally` で終える（件数は CLI が URL の一覧から数える）。すでに終わっているジョブは上書きしない |
| TR-044 | F-001、F-014 | CLI は、別のスレッドで30秒ごとに生きていることを示す時刻を更新する。`touch_job` が False（ジョブを失った）なら、メインのタスクを取り消し、スキャン結果を保存せず、メールを送らずに、終了コード 83 で終わる。結果の保存は `running` を同じトランザクションで確かめ、メールは送る直前に確かめる。取り消してもプロセスが終わらないときは、`os._exit(83)` で終える |
| TR-045 | F-014 | 時間切れ（`COALESCE(heartbeat_at, started_at)` が180秒より古い未終了）のジョブだけが、判定と更新を同じ `UPDATE` に書く条件付きの更新で `failed` になり、直前に更新されたジョブは対象にならない。`finish_job` と `cancel_job` は、すでに終わったジョブを上書きしない。部分一意インデックスは、登録の検査を通さない `INSERT` でも、同じプロファイルの2つ目の未終了のジョブを拒む |
| TR-046 | F-016 | 正本サーバーは、runner に `(profile, job_id)` を渡す。CLI が終えたジョブは書き換えず、CLI が終えずに終了したときだけ条件付きで `failed` にする。停止（`CancelledError`）でも、未終了のジョブだけを `failed` にし、起動時に未終了のジョブを `failed` にしない。既定の runner は、`WCM_JOB_ID` を渡し、停止のときは CLI を `terminate`（待っても終わらなければ `kill`）する |
| TR-047 | F-016 | ジョブの一覧・取得は、返す前に時間切れのジョブを `failed` にする。`POST /api/scans/{job_id}/cancel` は認証を必須とし、未終了のジョブを `cancelled` にして 200、存在しなければ 404 `job_not_found`、すでに終わっていれば 409 `job_not_cancellable` を返し、持ち主の終了は待たない |
| TR-048 | F-014 | スキーマの版 4 は、`heartbeat_at` と部分一意インデックスを足し、互換の印を 3 のまま上げない。版 3 の DB から移行でき、同じプロファイルに未終了のジョブが重なっていれば、確認フラグがなければ一覧を示して止まり、確認フラグがあれば最も新しい1件を残して `failed` にする。ドライランは何も変えない |
| TR-049 | F-018 | 管理用 CLI は、プロファイルを使うコマンドで `--profile` を必須とし、プロファイル名を `validate_profile_name` で検査する（不正なら DB を開かず終了コード 84）。DB は、`--db`、環境変数 `WCM_DB_PATH`、`<--base-dir>/data/web_cheacker.db` の順に決める。スキーマの版が古い DB は、`migrate` を案内して終了コード 78 で止まる |
| TR-050 | F-014、F-018 | `url list` / `add` / `delete` は、`SQLiteStateStore` を通して URL を扱い、他のプロファイルに触れない。重複は 86、不正な URL は 84、削除する URL がなければ 85、プロファイルのディレクトリがなければ 85。旧 `cheacker_url.json` は操作の前に一度だけ取り込み、読めなければ 81 |
| TR-051 | F-014、F-018 | `config show` は一元定義の既定値で補った有効な値と、出どころ・版番号を示す。`config set` は、型に合わせて値を読み、全項目を検査してから、1つの `BEGIN IMMEDIATE` の中で今の値に重ねて書く。1項目でも不合格なら何も書かず（84）、書く途中の失敗は ROLLBACK で通し番号も進まない。`config reset` は、行を消さずに値 NULL にして新しい版番号を振り、共通の設定・既定値へ戻す |
| TR-052 | F-014、F-018 | `profile delete-data` は、プロファイルの `urls` と `scan_jobs` の履歴を消し、設定の節の行は残して値 NULL・新しい版番号（巻き戻さない）にし、取り込みの記録を残す。他のプロファイルに触れない。プロファイルのディレクトリがなくても動く。未終了のジョブがあれば何も変えず 82 で断り、時間切れのジョブは断る理由にしない。確認で承認されなければ何も変えず 87 |
| TR-053 | F-014、F-018 | `job cancel` は、未終了のジョブだけを `cancelled` にして持ち主の `touch_job` を False にし、存在しない・すでに終わっているジョブは何も変えずに 85。`job list` は ID を示す |
| TR-054 | F-014、F-018 | `migrate` は、後ろの引数をそのまま `migrate_cli` へ渡し、`--db` と `--base-dir` がなければ補い、その終了コードで終わる。古い DB を移行したあとは、ほかのコマンドが使える |
| TR-055 | F-014、F-018 | `export` は、`cheacker_url.json`（`urls` の各行の8項目）と、すべての節の有効な値を書いた `config.yaml` を、UTF-8・LF で書き出す。取り込んでいない旧ファイルがプロファイルに残っていれば 86 で断り、書き出し先に同名のファイルがあれば `--force` がない限り 86 |
| TR-056 | F-014、F-018 | `import` は、確認のあと、`Connection.backup` で置き換え前の DB のバックアップを取り、ファイルの内容で `urls` と設定を置き換え、節ごとに新しい版番号を振り、前回の `.imported` を上書きする。確認で承認されない・未終了のジョブがある・読めないファイルがある・バックアップが失敗する場合は、何も変えない。`export` したファイルを `import` すると、同じ状態に戻る |

---

## 8. 作成完了チェック

- [x] 対象機能一覧、機能ID、公開範囲を記入した。
- [x] 機能ごとの制御フロー・入出力・エラー処理を記入した。
- [x] DTO を記入し、永続化形式は WCM-DS-001 へ委譲した。
- [x] 状態遷移とエラー処理一覧を記入した。
- [x] 機能テスト要件（TR-xxx）を記入し、テストケースを再掲していない。
- [x] 具象ソースコードを掲載していない。

---

## 9. 改訂履歴 (Change Log)

| 版数     | 改訂日     | 変更者 | 変更内容・変更理由 (Why)                                                                                                                                                                                         |
| :------- | :--------- | :----- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Rev.0.1  | 2026-11-24 | xzyozi | 既存実装（develop 7f5d248）から逆起こしして新規作成。設計書が未整備だったため                                                                                                                                    |
| Rev.0.2  | 2026-11-24 | xzyozi | src 配下への移行、品質評価の分離（search_quality）、utils 集約に合わせてパスを更新。タイムゾーンなし日時の扱いと、本流で到達しない「結果なしページ」分岐を追記                                                   |
| Rev.0.3  | 2026-11-24 | xzyozi | レビュー指摘に基づき、状態が更新される条件、Fullの二重実行、セレクタ候補、ページ番号の判定、util の関数、通知の挙動などを現状の動作に修正。対応の検討は #92 で管理                                               |
| Rev.0.4  | 2026-11-26 | xzyozi | #99（#92 グループB）に基づき、未使用・防御分岐の扱い、撮影無効時の通知表示仕様、`cheack.bat` の整合を反映して現行仕様として確定                                                                                  |
| Rev.0.5  | 2026-11-26 | xzyozi | #98（#92 グループA）の不具合修正に伴い、ハッシュ未変化時のメタデータ保存（`update_scan_metadata`）、ループ上限時のセレクタ候補、画像ファイル名サニタイズ、SMTP接続クローズの記述を更新                           |
| Rev.0.6  | 2026-11-26 | xzyozi | #89 に伴い、Full/Quick からの `make_tree` 呼び出し（`wait_for_load=False`・Quick は `include_children=False`・一括JS取得）を更新                                                                                 |
| Rev.0.7  | 2026-11-29 | xzyozi | #104（ADR-003）に伴い、`sqlite_store`（F-014）・`web_api.auth`（F-015）・`web_api.server`（F-016）・`web/` UI ワークスペース（F-017）の詳細制御、REST API 契約、ジョブ状態遷移、機能テスト要件を追加             |
| Rev.0.8  | 2026-12-01 | xzyozi | #112 の `mail.yaml` 任意化に伴う改訂履歴を追記。メール通知の有効判定を `User.email_enabled`（`User.notification_config` は dict 以外を空辞書として扱う）に集約し、`NotificationManager` もこれを参照するよう更新 |
| Rev.0.9  | 2026-12-02 | xzyozi | `main()` のメール用一時ディレクトリを実行ごとの `tempfile.mkdtemp(prefix="wcm_temp_")` へ変更し、`web_api.server` から `--allow-insecure-local` 無認証起動オプションを削除して常時フェイルクローズ化             |
| Rev.0.10 | 2026-12-03 | xzyozi | #116 の監視URL一覧のカード表示（`CardGridView`）を 3.13 に反映。6章の起動拒否の事象名を、無認証起動オプションの削除（Rev.0.9）に合わせて「認証の環境変数が未設定」へ修正                                         |
| Rev.0.11 | 2026-12-03 | xzyozi | #117（ADR-004/005 の承認）に伴い、未実装の変更予定を 1.4 に追加した（作業 D-1〜D-7 ごとの書き換える節と内容）。2章以降の現行実装の記述は変えていない                                                             |
| Rev.0.12 | 2026-12-03 | xzyozi | #117 D-1（ADR-005）の実装に伴い、スキーマの版管理と移行（開くときの判定、移行の手順、移行のコマンド）を 3.11 に追加し、3.12 の起動検証、6章のエラー処理、TR-036・TR-037 を追記。1.4 から D-1 を削除              |
| Rev.0.13 | 2026-12-03 | xzyozi | #117 D-2（#115、ADR-004 2.4）の実装に伴い、`DataManager` を `SQLiteStateStore` 経由の読み書き（変わった行のスキャン結果の項目だけを `id` ごとに書く）へ、3.11 の JSON 同期のメソッドを `import_url_file_once` と `update_scan_results` へ、3.12 のスキャンジョブを DB 直接更新（`WCM_DB_PATH`）へ改め、6章と TR-038 を追記。1.4 から D-2 を削除 |
| Rev.0.14 | 2026-12-04 | xzyozi | #117 D-3（ADR-004 2.4）の実装に伴い、設定を SQLite の節ごとの行へ移した。3.1 の手順（`config.yaml` の取り込み）、3.2 の設定の解決と一元定義（`storage.app_config`）、3.11 の設定のメソッドと移行のコマンド、3.12 の設定の取得・保存（`PATCH` の追加、`PUT` の非推奨化）、4.2、4.3、6章、TR-001 を改め、TR-039〜TR-042 を追記。1.4 から D-3 を削除 |
| Rev.0.15 | 2026-12-04 | xzyozi | #117 D-5（ADR-004 2.6）の実装に伴い、スキャンのジョブの持ち主を CLI にした。3.1 に、ジョブの確保（登録・引き継ぎ）、生きていることを示す時刻、ジョブを失ったときの動き、終了コード 78〜83 の一覧、3.2 に `DataManager` の `job_id`、3.11 にジョブのメソッド（`adopt_job`・`touch_job`・`fail_stale_jobs`・`finish_job_if_running`・`cancel_job`・`is_job_running`、`try_create_running_job` と `update_scan_results` の変更）と移行の確認（版 4）、3.12 に runner の `(profile, job_id)`、条件付きの `failed`、停止時の扱い、時間切れの処理、取り消し API を、4.3、5章、6章に反映し、TR-029 を改め、TR-043〜TR-048 を追記。起動時の一括 `failed`（`fail_interrupted_jobs`）を廃止。1.4 から D-5 を削除 |
| Rev.0.16 | 2026-12-07 | xzyozi | #117 D-7（ADR-004 2.4）の実装に伴い、管理用 CLI（F-018、`storage.admin_cli`）を 1.3 と 3.14 に追加した。URL の一覧・追加・削除、設定の表示・変更・共通の設定へ戻す、プロファイルの DB のデータの削除、ジョブの取り消し、移行、書き出しと取り込み直しの契約、確認のプロンプト、終了コード 84〜87（3.1）を定めた。3.11 に、`SQLiteStateStore` の `count_profile_data`・`delete_profile_data`・`replace_profile_data`・`update_config_items`・`reset_config_sections` を足し、6章に管理用 CLI の事象を、TR-049〜TR-056 を追記。1.4 から D-7 を削除 |
| Rev.0.17 | 2026-12-07 | xzyozi | #117 D-3 の画面側の実装に伴い、3.13 の `@wcm/web-cheacker` に、設定の保存を PATCH（変えた節だけ、版番号つき、409 は最新を読み直して再保存を促す）にしたこと（`patchConfig`、`configPatch.ts`）を追記し、TR-035 に反映した。`screenshot.enabled` の画面の初期値を偽にした |
| Rev.0.18 | 2026-12-07 | xzyozi | スキャンの取り消しを、失敗（`failed`）と区別する終了状態 `cancelled` にした。3.11（`cancel_job`、`finish_job_if_running`）、3.12（取り消し API の応答）、3.14（`job cancel`）、4.3（`OpsJob.status`）、状態遷移、TR-053 を改め、3.13 に画面の取り消しの操作（`cancelScan`、`JobRunnerPanel` の `onCancel`）と、スキャン開始の 409 の表示の分け方を追記した。frontmatter の version を、改版履歴に合わせて 0.18 にした |
