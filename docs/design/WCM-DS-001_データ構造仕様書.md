---
title: "データ構造仕様書"
document_type: "data_structure_specification"
document_number: "WCM-DS-001"
document_role: "normative"
ssot_scope: "persistent_data"
status: "draft"
version: "0.7"
created_at: "2026-11-24"
updated_at: "2026-12-02"
author: "xzyozi"
owner: "xzyozi"
purpose: "Web更新チェッカーが永続化・読込するファイルおよびSQLiteデータベースの構造、保存状態、原子置換、排他制御、設定の既定値を定義するため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../README.md）"
  - "WCM-BD-001 基本設計書正本（相対パス: ./WCM-BD-001_基本設計書.md）"
  - "WCM-DD-001 詳細設計書正本（相対パス: ./WCM-DD-001_詳細設計書.md）"
  - "ADR-003 Web管理画面の閉域公開方式・control-sync-ui連携・SQLite部分移行（相対パス: ../adr/ADR-003_web-ui-control-sync-and-sqlite.md）"
---

# データ構造仕様書（Web更新チェッカー 永続化データ・設定・保存状態）
**URL状態JSON、SQLiteデータベース、設定YAML、画像・ログ・抽出結果の配置と保存契約**

---

## 1. 概要

### 1.1 本書の目的と範囲

本システムがディスクへ書き込む、またはディスクから読み込むデータの構造を定義する。モジュール間で受け渡すメモリ上のデータ（DTO）および Web API の入出力表現は WCM-DD-001 を正本とする。

- **対象範囲**: URL状態ファイル（`cheacker_url.json`）、SQLiteデータベース（`data/web_cheacker.db`: `urls`, `scan_jobs`, `relay_rooms`, `relay_events`, `relay_control_responses`, `relay_event_dedup`）、通知設定、アプリ設定、画像、一時フォルダ、ドメイン別抽出結果、ログ、品質評価設定。
- **対象外範囲**: 認証用環境変数（`WCM_AUTH_*`、`WCM_TOKEN_SECRET`、`WCM_TOKEN_TTL_SECONDS` は実行時メモリ上のみで扱い永続化しない。仕様は WCM-BD-001 / WCM-DD-001）、プロジェクト管理のためのファイル（`pyproject.toml`、`uv.lock`、`web/package.json` 等は環境・開発基盤の範囲）、ブラウザ側 IndexedDB（`ops-ui-sync` はクライアント一時キャッシュ）。
- **本書の正本範囲**: `persistent_data`。
- **記述の基準**: 本書は現行実装の挙動を記述する。

### 1.2 データ配置の全体像

```mermaid
flowchart LR
    subgraph Repo ["リポジトリ管理下"]
        Sample["users/sample/*.sample"]
        Common["users/config.yaml 共通設定"]
        QConf["src/search_quality/config/*.json"]
    end

    subgraph Profile ["ユーザープロファイル Git管理対象外"]
        Url["users/名前/cheacker_url.json"]
        Mail["users/名前/mail.yaml"]
        UConf["users/名前/config.yaml"]
        Imgs["users/名前/data/images/*.png"]
        Json["users/名前/json/ 作成のみ"]
    end

    subgraph Runtime ["実行時生成 Git管理対象外"]
        DB[("data/web_cheacker.db<br/>SQLite WAL")]
        Dom["data/ドメイン.json"]
        Temp["OS一時フォルダ (wcm_temp_*/*.png)"]
        Log["log/web-chk_日時.log"]
    end

    Sample -.->|コピーして実設定化| Url
    Sample -.->|コピーして実設定化| Mail
    Common -->|ユーザー専用が無い場合| UConf
    Url <-->|双方向同期 / 原子置換| DB
```

| 区分         | パス（カレントディレクトリ基準）                      | 生成・更新者                       | Git管理          | 書き込み契機                      |
| :----------- | :---------------------------------------------------- | :--------------------------------- | :--------------- | :-------------------------------- |
| URL状態（JSON） | `users/<名前>/cheacker_url.json`                   | `DataManager`（初期作成は `User`） / `SQLiteStateStore` | 対象外 | スキャン完了後・画像名反映後の2回、および Web API URL 編集・スキャン起動直前 |
| 状態・ジョブDB | `data/web_cheacker.db`                              | `SQLiteStateStore`                 | 対象外           | Web API 経由の URL 編集、スキャンジョブ開始/終了/起動時リカバリ、JSON 同期時 |
| 通知設定     | `users/<名前>/mail.yaml`                              | 運用者が作成                       | 対象外           | 実行時は読み取りのみ（Web API からは一切読み書き・返却しない） |
| アプリ設定   | `users/<名前>/config.yaml` または `users/config.yaml` | 運用者が作成 / Web API（プロファイル専用のみ更新） | 共通設定のみ対象 | 実行時は読み取りのみ。Web API `PUT` 時は一意一時ファイル＋`os.replace` で原子保存 |
| 永続画像     | `users/<名前>/data/images/*.png`                      | `save_screenshot`                  | 対象外           | 差分URLごと（Web API から読み取り配信） |
| メール用画像 | OS 一時ディレクトリ配下 `wcm_temp_*/*.png`            | `save_screenshot`                  | 対象外           | 差分URLごと。実行ごとに作成し `finally` で削除 |
| 抽出結果     | `data/<ドメイン>.json`                                | `utils.file_handler.save_json`     | 対象外           | Fullスキャン成功ごと              |
| ログ         | `log/web-chk_<YYYYMMDD_HHMMSS>.log`                   | `utils.setup_logger`               | 対象外           | 実行中（Web API から末尾読み取り） |
| 品質評価設定 | `src/search_quality/config/*.json`                    | 開発者                             | 対象             | 実行時は読み取りのみ              |

---

## 2. URL状態ファイル（`cheacker_url.json`）

JSON配列で、1要素が監視対象1URLに対応する。正本となる唯一の永続状態である。

### 2.1 レコード定義

| フィールド           | 型           | 必須  | 既定・空値 | 内容・制約                                                                                                                                                                                                                                            |
| :------------------- | :----------- | :---: | :--------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `url`                | 文字列       | 必須  | -          | 監視対象URL。空は処理対象外。最新ページへ追従した場合は追従先へ更新される                                                                                                                                                                             |
| `run_code`           | 文字列       | 任意  | 空         | 最後に保存した時刻（ISO 8601 UTC）。保存のたびに全行が同じ値へ上書きされる                                                                                                                                                                            |
| `result_vl`          | 文字列       | 任意  | 空         | メインコンテンツの `links`（`str` 化したリスト）のSHA-256（16進64桁）。更新判定の基準                                                                                                                                                                 |
| `updated_datetime`   | 文字列       | 任意  | 空         | 最後に状態を更新した時刻（ISO 8601 UTC）                                                                                                                                                                                                              |
| `full_scan_datetime` | 文字列       | 任意  | 空         | 最後にFullスキャンが成功した時刻。空の場合は次回Full                                                                                                                                                                                                  |
| `css_selector_list`  | 文字列の配列 | 任意  | 空配列     | Quickスキャンで試すセレクタ。先頭は、Fullが選んだ、またはQuickで成功したセレクタ。ハッシュ未変化時もFull結果およびQuickでの並べ替え結果が保存される。空の場合は次回Full |
| `web_page_type`      | 文字列       | 任意  | 空         | `plane`、`page_changer`、`not_quickscan` のいずれか。空は初回扱い（Full、状態を必ず更新）                                                                                                                                                             |
| `image_filename`     | 文字列       | 任意  | 空         | 永続画像のファイル名（パスを含まない）                                                                                                                                                                                                                |

読み込み時の補正:

- `image_filename`、`css_selector_list` の列が無ければ追加する（旧形式からの無停止移行）。
- 欠損値（null）は、`web_page_type`、`result_vl`、`full_scan_datetime`、`image_filename` について空文字へ置換する。
- `css_selector_list` が配列でない場合は空配列にする。
- 未知のフィールドは読み込み後も表に保持され、再保存でそのまま出力される。

時刻値は ISO 8601（UTC、末尾 `Z`）で保存する。読み込みは旧形式（`YYYYMMDD HH:MM:SS`、`YYYY-MM-DD HH:MM:SS` など）も受け付け、UTC として解釈する。タイムゾーンを持たない文字列も UTC として扱う。

### 2.2 保存状態（URL1件の状態分類）

| 状態分類       | 判別条件（保存値）                                                   | 次回実行時の挙動                                         |
| :------------- | :------------------------------------------------------------------- | :------------------------------------------------------- |
| 未登録（初回） | `web_page_type` が空                                                 | Full。結果は必ず保存する。差分として通知される           |
| Quick可能      | セレクタ非空、`web_page_type` 設定済、Full日時から4日未満            | Quick                                                    |
| Full再実施対象 | セレクタ空、またはFull日時が空、または4日以上経過                    | Full                                                     |
| 失敗直後       | セレクタ空かつFull日時が空（`result_vl`、`updated_datetime` は保持） | Full。ハッシュを保持するため失敗自体は更新扱いにならない |

状態の遷移条件は WCM-DD-001 §5 を正本とする。

### 2.3 初期ファイル

- `users/sample/cheacker_url.json.sample` が雛形である。`url` のみを書けば足りる。
- ファイルが無い場合、`User` が空ファイルを作成する。空ファイルや不正なJSONは「列だけを持つ空の表」として扱われ、URLは0件になる。

---

## 3. 通知設定（`mail.yaml`）

| キー                  | 型     | 必須  | 内容                                      |
| :-------------------- | :----- | :---: | :---------------------------------------- |
| `gmail.receiver_mail` | 文字列 | 必須  | 通知の宛先                                |
| `gmail.account`       | 文字列 | 必須  | 送信元アカウント。SMTPログインにも使う    |
| `gmail.password`      | 文字列 | 必須  | Gmailのアプリパスワード。平文で保存される |

- 雛形は `users/sample/mail.yaml.sample`。実ファイルは Git管理対象外。雛形にある `Settings.sendmail`（0/1）は、実装から参照されない。
- ファイルが無い場合、起動に失敗する。内容が空（YAMLがnull）の場合は、メール送信を行わず警告のみ。
- 文字コードの指定なしで読み込む（実行環境の既定に従う）。ASCII範囲の記述を推奨する。
- **Web API 公開除外**: `mail.yaml` に含まれるメールアカウント・アプリパスワード等の認証情報は、Web API（`src/web_api/server.py`）の取得・更新・一覧対象から厳格に除外される（ADR-003）。

---

## 4. 書き込みの契約（原子置換・排他制御）

原子置換の保証対象は `cheacker_url.json`、Web API 経由で保存する `users/<名前>/config.yaml`、および SQLite（`data/web_cheacker.db`）のトランザクション更新である。抽出結果 JSON（`data/<ドメイン>.json`）等の他ファイルは単純な上書きまたは新規作成であり、原子性は保証しない。

### 4.1 原子置換

| 経路 | 対象ファイル | 手順・一時ファイル規則 | 失敗時の扱い |
| :--- | :--- | :--- | :--- |
| `DataManager.save_data`（CLI / スキャン本体） | `cheacker_url.json` | 1. スレッドロックを取得する<br>2. 全行の `run_code` を現在時刻にする<br>3. `<保存先>.tmp` へ全体を書出す（インデント4、UTF-8、`ensure_ascii=False`）<br>4. `os.replace` で保存先へ置換する | 既存ファイルは壊れない。`.tmp` は残り得るが次回保存時に上書きされる |
| `atomic_write_text`（Web API / `SQLiteStateStore`） | `users/<名前>/config.yaml`、`cheacker_url.json`（`export_urls_to_json`） | 1. 親ディレクトリを確認・作成する<br>2. 対象と同一ディレクトリへ `tempfile.NamedTemporaryFile` で一意な一時ファイル（`.<ファイル名>.<ランダム>.tmp`、`delete=False`、UTF-8）を作成する<br>3. `os.replace` で対象ファイルへ置換する | 既存ファイルは壊れない。書き込み・置換の失敗時は `finally` で一時ファイルを `unlink(missing_ok=True)` で削除する |

- `DataManager.save_data` は 1 回のスキャン実行で 2 回呼ばれる（スキャン直後、画像ファイル名の反映後）。1 回目の後に失敗しても、スキャン結果は残る。

### 4.2 排他制御

- **CLI 単体実行（`DataManager`）**: スレッドロック（プロセス内）で読み込みと保存を囲む。処理は単一スレッドの asyncio で動くため、同一プロセス内の同時実行タスクはメモリ上の表の別行を更新する。ただし CLI 直接実行同士のプロセス間ロックは無いため、同一プロファイルを CLI で二重起動すると後勝ち上書きで更新が失われ得る。
- **Web API / SQLite ストア（`SQLiteStateStore`）**: `data/web_cheacker.db` は WAL モード（`PRAGMA journal_mode=WAL`、`PRAGMA busy_timeout=5000`）で動作し、プロファイル単位の JSON 初回取込・再同期・スキャンジョブ重複検査は `BEGIN IMMEDIATE` トランザクションでプロセス間・接続間の排他を行う。さらに `scan_jobs` により同一プロファイルで `status IN ('queued', 'running')` のジョブが存在する場合は新規起動を拒否（`ScanAlreadyRunningError`）する。
- Web API 管理下のスキャンと運用者による CLI 直接実行は同時に重ねない運用とする（詳細は 11.3 の双方向同期ルールを参照）。

### 4.3 読込失敗時の扱い

| 事象                   | 扱い                                                         |
| :--------------------- | :----------------------------------------------------------- |
| ファイルが無い         | 空の状態で開始する（保存時に新規作成される）                 |
| JSONが不正、または空   | 空の状態で開始する。既存ファイルは、次回の保存で上書きされる |
| 一部のフィールドが欠損 | 2.1 の補正を行う                                             |

注意: JSONが不正な場合に空の状態で開始して保存すると、元のファイルの内容は失われる。バックアップ機構は無いため、運用者は別途退避する。

---

## 5. 抽出結果ファイル（`data/<ドメイン>.json`）

Fullスキャン成功のたびに、`DOMTreeSt.to_dict()` の結果をUTF-8の整形JSONで保存する（監視本流が参照しない、確認・デバッグ用の出力）。

| 項目       | 内容                                                                                                                                             |
| :--------- | :----------------------------------------------------------------------------------------------------------------------------------------------- |
| ファイル名 | `<URLのネットロケーション部>.json`。ファイル名に使えない文字（ポート番号の `:` など）は `_` に置換する。ネットロケーションが空の場合は `unknown` |
| 上書き     | 同一ドメインの複数URLは、最後に成功したFullスキャンの結果で上書きされる                                                                          |
| 内容       | DOMツリー全体（子要素、座標、属性、リンク、スコア、セレクタ、品質評価項目）。`url` は含まれない                                                  |
| 肥大化     | 本文領域のツリー全体を含む。サイズの上限や世代管理は無い                                                                                         |

---

## 6. アプリ設定（`config.yaml`）

解決順序は、`users/<名前>/config.yaml`、`users/config.yaml`、空設定。キーが無い場合の既定値は実装内に定義されている。

| キー                           | 型     | 実装の既定値     | 内容                                                                               |
| :----------------------------- | :----- | :--------------- | :--------------------------------------------------------------------------------- |
| `scan.worker_threads`          | 整数   | 2                | 同時スキャン数（実体は非同期タスクの同時実行数）                                   |
| `scan.timeout_per_url`         | 数値   | 60               | 1URLの処理時間の閾値（秒）。超過は記録のみ                                         |
| `notification.type`            | 文字列 | `none`           | `email` または `none`                                                              |
| `notification.notify_on_error` | 真偽   | 偽               | エラー一覧をメールで通知するか。`type` が `email` のときのみ有効                   |
| `screenshot.enabled`           | 真偽   | 偽               | 差分URLのスクリーンショットを撮るか。`notification.type` は参照されない            |
| `screenshot.temporary_dir`     | 文字列 | （参照されない） | 互換のため YAML 上に存在しても実装では参照・削除しない。メール用一時画像は実行ごとに生成する OS 一時ディレクトリ（`wcm_temp_*`）を使用 |
| `screenshot.email_width`       | 整数   | 500              | メール用画像の幅（px）                                                             |
| `screenshot.permanent_width`   | 整数   | 1920             | 永続画像の幅（px）                                                                 |
| `screenshot.permanent_dir`     | 文字列 | （廃止・参照されない） | 現行の共通設定・READMEからは削除済み。旧設定ファイルに残っていても実装は参照せず、実際の保存先は `users/<名前>/data/images` 固定 |

共通設定 `users/config.yaml`（リポジトリ管理）は、通知種別 `email`、エラー通知 無効、撮影 有効を設定している。

Web API（`PUT /api/profiles/{profile}/config`）から更新できるのはプロファイル専用の `users/<名前>/config.yaml` のみであり、許可セクションは `scan`、`notification`、`screenshot` の 3 つに限定される。保存時は一意な一時ファイルと `os.replace`（`atomic_write_text`）により原子置換される。

---

## 7. 画像ファイル

| 項目           | 内容                                                                                                                                                                                                                         |
| :------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 形式           | PNG（フルページ撮影後、指定幅へ縮小して上書き）                                                                                                                                                                              |
| ファイル名     | `<ドメイン（. を _ に置換）>_<パス最終要素、無ければ index>_<パスのMD5先頭8桁>.png`                                                                                                                                          |
| 上書き         | 同一URLは同名で上書きされる。ポート番号の `:` 等、ファイル名に使えない文字は `sanitize_filename_part` で `_` に置換される。永続画像は世代管理されない（過去の更新時点の画像は残らない） |
| 永続画像の参照 | `cheacker_url.json` の `image_filename`（ファイル名のみ）。保存先ディレクトリは `users/<名前>/data/images`                                                                                                                   |
| 一時画像       | 通知メールの添付用。実行の開始時と終了時（例外時も）にフォルダごと削除する                                                                                                                                                   |
| クエリ文字列   | ファイル名はパスのみから作る。クエリ違いの別URLは衝突し得る                                                                                                                                                                  |

---

## 8. ログファイル

| 項目           | 内容                                                                                                                                                                                                                               |
| :------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 配置・名前     | `log/web-chk_<YYYYMMDD_HHMMSS>.log`（プロセス起動時の時刻）。実行1回につき1ファイル                                                                                                                                                |
| 出力レベル     | `web-cheacker` ロガー（`web-cheackerV3.py`、`content_extractor/core.py`）は、ファイルがDEBUG以上、標準出力がINFO以上。他のモジュールのロガーはファイルへ出力せず、標準出力または標準loggingのみ |
| ローテーション | 1ファイル10MBで切替、5世代保持                                                                                                                                                                                                     |
| 文字コード     | UTF-8                                                                                                                                                                                                                              |
| 保持・削除     | 古い実行のログを削除する仕組みは無い。運用者が整理する                                                                                                                                                                             |
| 含まれる情報   | URL、DataFrame全体（URL、ハッシュ、セレクタ等）、抽出したセレクタ、スタックトレース。認証情報は含まれない                                                                                                                          |

---

## 9. 品質評価の設定ファイル（`src/search_quality/config/`）

| ファイル                 | キー                                                                                                                                | 既定（ファイル不備時の実装内既定）                        |
| :----------------------- | :---------------------------------------------------------------------------------------------------------------------------------- | :-------------------------------------------------------- |
| `quality_config.json`    | `sqs_weights`（`result_count`、`avg_relevance`、`relevance_variance`、`max_relevance`）、`sqs_thresholds`（`valid`、`low_quality`） | 重み 0.2 / 0.4 / 0.2 / 0.2。閾値 60 / 20                  |
| `no_results_config.json` | `keywords`（結果なしを示す語句の配列）、`no_results_selectors`、`expected_results_selectors`                                        | 実装内の既定語句（日英8語）、セレクタ4件、期待コンテナ3件 |

- ファイルが無い、またはJSONが不正な場合は、警告して実装内の既定値へ切り替える。キー単位の補完は行わない（ファイルが読めたときは、キー欠落でエラーになり得る）。

---

## 10. 移行・互換性

| 項目                 | 方針                                                                                   |
| :------------------- | :------------------------------------------------------------------------------------- |
| 旧形式の時刻         | 読み込みは旧形式も受け付け、保存時にISO 8601へ統一される                               |
| 旧形式のレコード     | 列が不足していれば補う。旧版のCSV（`data/cheacker_url.csv`）は現行実装から参照されない |
| 新規フィールドの追加 | 読み込み時に補う処理を追加し、雛形（`.sample`）を同時に更新する                        |
| バージョン識別       | ファイルにスキーマのバージョンは持たない                                               |
| JSON と SQLite の共存 | 初回 Web API アクセス時に `urls` テーブルが空なら `cheacker_url.json` から自動取込し、以後は双方向同期する。`cheacker_url.json` は継続して書き出されるため、Web API を停止すれば従来の CLI 単体運用へ即座に戻せる |

---

## 11. SQLite データベース（`data/web_cheacker.db`）

Web 管理画面・HTTP API における URL 監視状態、スキャンジョブ排他・履歴、および将来の `@csu/relay` 永続状態を管理する SQLite データベース。Git 管理対象外（`data/` 配下）。

### 11.1 接続・PRAGMA 構成

| 項目 | 設定値 | 目的 |
| :--- | :--- | :--- |
| ジャーナルモード | `PRAGMA journal_mode=WAL` | 読み取りと書き込みの並行性向上、WAL ファイルでの整合性確保 |
| 外部キー制約 | `PRAGMA foreign_keys=ON` | 参照整合性の有効化 |
| ロック待機タイムアウト | `timeout=5.0` / `PRAGMA busy_timeout=5000` | 同時アクセス時の 5 秒待機による一時的ビジー回避 |
| トランザクション制御 | `isolation_level=None`（明示制御） | 排他が必要な操作で `BEGIN IMMEDIATE` 〜 `COMMIT` / `ROLLBACK` を明示実行 |

### 11.2 テーブル・インデックス定義

#### `urls` テーブル（監視対象URLおよびスキャン状態）

| カラム名 | 型 | NULL | 既定値 | 制約・内容 |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `INTEGER` | 不可 | 自動採番 | `PRIMARY KEY AUTOINCREMENT`。一覧取得時の並び順基準（`id ASC`） |
| `profile` | `TEXT` | 不可 | - | ユーザープロファイル名。`UNIQUE(profile, url)` の一部 |
| `url` | `TEXT` | 不可 | - | 監視対象URL（`http`/`https` 検証済み）。`UNIQUE(profile, url)` の一部 |
| `run_code` | `TEXT` | 不可 | `''` | 最終保存時刻（ISO 8601 UTC） |
| `result_vl` | `TEXT` | 不可 | `''` | メインコンテンツ `links` の SHA-256（16進64桁） |
| `updated_datetime` | `TEXT` | 不可 | `''` | 最終状態更新時刻（ISO 8601 UTC） |
| `full_scan_datetime` | `TEXT` | 不可 | `''` | 最終 Full スキャン成功時刻（ISO 8601 UTC） |
| `css_selector_list` | `TEXT` | 不可 | `'[]'` | Quick スキャン用セレクタ配列を JSON 文字列として保存 |
| `web_page_type` | `TEXT` | 不可 | `''` | `plane` / `page_changer` / `not_quickscan` / 空文字 |
| `image_filename` | `TEXT` | 不可 | `''` | 永続スクリーンショット画像ファイル名（パスなし） |
| `created_at` | `TEXT` | 不可 | - | DB レコード登録時刻（ISO 8601 UTC） |

- インデックス: `idx_urls_profile`（`urls(profile)`）。

#### `scan_jobs` テーブル（スキャンジョブ実行履歴・排他制御）

| カラム名 | 型 | NULL | 既定値 | 制約・内容 |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `TEXT` | 不可 | - | `PRIMARY KEY`。UUID v4 文字列 |
| `profile` | `TEXT` | 不可 | - | 対象ユーザープロファイル名 |
| `status` | `TEXT` | 不可 | - | `'queued'` / `'running'` / `'succeeded'` / `'failed'`（`queued`/`running` が排他・起動時リカバリ対象） |
| `trigger_source` | `TEXT` | 不可 | - | 起動元識別子（Web API からは `'web'`） |
| `started_at` | `TEXT` | 不可 | - | ジョブ開始時刻（ISO 8601 UTC） |
| `finished_at` | `TEXT` | 不可 | `''` | ジョブ終了時刻（ISO 8601 UTC、実行中は空文字） |
| `exit_code` | `INTEGER` | 可 | `NULL` | サブプロセス（`web-cheackerV3.py`）の終了コード |
| `error_message` | `TEXT` | 不可 | `''` | 失敗・中断・リカバリ時のエラーメッセージ |
| `summary_json` | `TEXT` | 不可 | `'{}'` | 完了サマリ JSON 文字列（例: `{"url_count": <件数>}`） |

- インデックス: `idx_scan_jobs_profile_started`（`scan_jobs(profile, started_at DESC)`）。

#### `relay_rooms` テーブル（`@csu/relay` `RelayStorePort` ルーム状態用）

| カラム名 | 型 | NULL | 既定値 | 制約・内容 |
| :--- | :--- | :---: | :--- | :--- |
| `room_key` | `TEXT` | 不可 | - | `PRIMARY KEY`（`"<tenantId>\u0000<roomId>"`）。同期ルーム識別子 |
| `state_json` | `TEXT` | 不可 | - | ルーム状態スナップショット JSON（`controlSeq`, `control`, `leaseExpiresAt`, `eventSeq`） |
| `updated_at` | `TEXT` | 不可 | - | 最終更新時刻（ISO 8601 UTC） |

#### `relay_events` テーブル（`@csu/relay` `RelayStorePort` イベント履歴用）

| カラム名 | 型 | NULL | 既定値 | 制約・内容 |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `INTEGER` | 不可 | 自動採番 | `PRIMARY KEY AUTOINCREMENT` |
| `room_key` | `TEXT` | 不可 | - | 同期ルーム識別子。`UNIQUE(room_key, seq)` の一部 |
| `seq` | `INTEGER` | 不可 | - | ルーム内イベント連番。`UNIQUE(room_key, seq)` の一部 |
| `payload_json` | `TEXT` | 不可 | - | イベントペイロード JSON（`targetId`, `eventId`, `payload` 等） |
| `created_at` | `TEXT` | 不可 | - | 記録時刻（ISO 8601 UTC） |

#### `relay_control_responses` テーブル（制御更新の冪等応答キャッシュ用）

| カラム名 | 型 | NULL | 既定値 | 制約・内容 |
| :--- | :--- | :---: | :--- | :--- |
| `room_key` | `TEXT` | 不可 | - | 複合主キー（`PRIMARY KEY (room_key, request_id)`） |
| `request_id` | `TEXT` | 不可 | - | クライアント発行リクエスト識別子 |
| `control_seq` | `INTEGER` | 不可 | - | 確定済み `controlSeq` |
| `expires_at` | `INTEGER` | 不可 | - | キャッシュ有効期限（エポックミリ秒） |

- インデックス: `idx_relay_control_responses_expires`（`relay_control_responses(expires_at)`）。

#### `relay_event_dedup` テーブル（`(targetId, eventId)` 重複排除用）

| カラム名 | 型 | NULL | 既定値 | 制約・内容 |
| :--- | :--- | :---: | :--- | :--- |
| `room_key` | `TEXT` | 不可 | - | 複合主キー（`PRIMARY KEY (room_key, target_id, event_id)`） |
| `target_id` | `TEXT` | 不可 | - | 送信元ターゲット識別子 |
| `event_id` | `TEXT` | 不可 | - | クライアントイベント識別子 |
| `event_seq` | `INTEGER` | 不可 | - | 割当済み `seq`（重複再送時に同一値返却） |

### 11.3 `users/<プロファイル>/cheacker_url.json` との双方向同期ルール

既存の CLI（`src/web-cheackerV3.py`）は引き続き `users/<プロファイル>/cheacker_url.json` を直接読み書きするため、`SQLiteStateStore` は以下の契約で DB と JSON を双方向同期する。

| 同期方向・契機 | 実行メソッド | 動作仕様・整合性保証 |
| :--- | :--- | :--- |
| **JSON → DB（初回自動取込）**<br>Web API での URL 取得/追加/削除・スキャン起動時 | `import_urls_from_json_if_empty` | `BEGIN IMMEDIATE` 内で `urls` の該当プロファイル件数が `0` 件のときのみ `cheacker_url.json` を読込、`INSERT OR IGNORE` で取り込む（既に 1 件以上ある場合はスキップ）。不正 URL 行は警告ログを出して除外する |
| **DB → JSON（原子的書き出し）**<br>Web API での URL 追加・削除後、および Web スキャン起動直前 | `export_urls_to_json` | `urls` テーブルの該当プロファイル行（`id ASC`）を 2.1 と同一の 8 フィールド JSON 配列（`ensure_ascii=False`, `indent=4`）へ整形し、`atomic_write_text`（一意一時ファイル＋`os.replace`）で `cheacker_url.json` へ書き出す |
| **JSON → DB（スキャン結果反映）**<br>Web API 起動のスキャンサブプロセス正常終了（`exit_code == 0`）直後 | `sync_urls_from_json` | `cheacker_url.json` を読み込み、`BEGIN IMMEDIATE` 内で該当プロファイルの `urls` 行を全削除した上で JSON の全レコードを再挿入する。JSON が欠損・不正等で読込不能（`None`）の場合は DB 側を削除せず現状維持する |

- **CLI 直接実行時の注意**: Web API を経由せずに `src/web-cheackerV3.py` を直接実行した場合、`cheacker_url.json` のみが更新される。既に DB へ取込済みのプロファイルは `import_urls_from_json_if_empty` の対象外となるため、Web 管理画面から再度スキャンを実行するか再同期を行うことで最新状態が DB へ反映される。

---

## 12. 作成完了チェック

- [x] 永続化されるファイルとその所有者・書き込み契機を記入した。
- [x] URL状態の列定義、必須性、補正、状態分類を記入した。
- [x] 原子置換と排他制御の契約、およびその限界を記入した。
- [x] 設定の既定値とGit管理区分、機密情報の扱いを記入した。
- [x] SQLite スキーマ（`urls`・`scan_jobs`・`relay_rooms`・`relay_events`）と双方向同期ルールを記入した。
- [x] 具象ソースコードを掲載していない。

---

## 13. 改訂履歴 (Change Log)

| 版数    | 改訂日     | 変更者 | 変更内容・変更理由 (Why)                                                                                                                                  |
| :------ | :--------- | :----- | :-------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Rev.0.1 | 2026-11-24 | xzyozi | 既存実装（develop 7f5d248）から逆起こしして新規作成。設計書が未整備だったため                                                                             |
| Rev.0.2 | 2026-11-24 | xzyozi | 品質評価設定の配置（src/search_quality/config）、utils への集約に合わせてパスを更新。タイムゾーンなし日時の扱いを追記                                     |
| Rev.0.3 | 2026-11-24 | xzyozi | レビュー指摘に基づき、セレクタの保存条件、ロックの実態、ログの出力対象、画像ファイル名、`mail.yaml` の雛形キーを現状の動作に修正。対応の検討は #92 で管理 |
| Rev.0.4 | 2026-11-26 | xzyozi | #99（#92 グループB）に基づき、`screenshot.permanent_dir` の廃止扱いとログ出力範囲の仕様を確定                                                              |
| Rev.0.5 | 2026-11-26 | xzyozi | #98（#92 グループA）の不具合修正に伴い、`css_selector_list` のハッシュ未変化時更新と画像ファイル名の禁止文字サニタイズを反映                               |
| Rev.0.6 | 2026-11-29 | xzyozi | #104（ADR-003）に伴い、SQLite（`data/web_cheacker.db`: `urls`・`scan_jobs`・`relay_rooms`・`relay_events`）のスキーマ、`cheacker_url.json` との双方向同期ルール、一意一時ファイル＋`os.replace` による原子置換、`mail.yaml` の Web API 非公開方針を追加 |
| Rev.0.7 | 2026-12-02 | xzyozi | メール用一時画像を `tempfile.mkdtemp(prefix="wcm_temp_")` による実行ごとの OS 一時ディレクトリへ変更し、`screenshot.temporary_dir` を実装上非参照・非削除とする旨を反映 |
