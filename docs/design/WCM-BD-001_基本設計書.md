---
title: "基本設計書"
document_type: "basic_design"
document_number: "WCM-BD-001"
document_role: "normative"
ssot_scope: "system_architecture"
status: "draft"
version: "0.17"
created_at: "2026-11-24"
updated_at: "2026-12-07"
author: "xzyozi"
owner: "xzyozi"
purpose: "Web更新チェッカーの目的・コンポーネント分離・責務境界・横断方針を、現行実装から逆起こしして明記し、改修時の設計のブレを防ぐため"
related_documents:
  - "ドキュメントガバナンス（相対パス: ../README.md）"
  - "用語集（相対パス: ../../CONTEXT.md）"
  - "WCM-DD-001 詳細設計書正本（相対パス: ./WCM-DD-001_詳細設計書.md）"
  - "WCM-DS-001 データ構造仕様書正本（相対パス: ./WCM-DS-001_データ構造仕様書.md）"
  - "ADR-002 例外処理方針とRuff BLE/B適用基準（相対パス: ../adr/ADR-002_exception-handling-policy.md）"
  - "ADR-003 Web管理画面の閉域公開方式・control-sync-ui連携・SQLite部分移行。ADR-004 で置換（相対パス: ../adr/ADR-003_web-ui-control-sync-and-sqlite.md）"
  - "ADR-004 管理画面の業務データの正本と変更の配信、閉域公開の認証（相対パス: ../adr/ADR-004_web-ui-data-ownership-and-change-notification.md）"
  - "ADR-005 DB スキーマの移行と、前の版との互換の決まり（相対パス: ../adr/ADR-005_db-schema-migration-and-compatibility.md）"
  - "Python プロジェクト環境構築手順書 (uv版)（相対パス: ../setup/python_setup.md）"
  - "依存関係管理（相対パス: ../setup/dependency_management.md）"
  - "content_extractor モジュール 詳細テスト設計書（相対パス: ../test/test_design_content_extractor.md）"
---

# 基本設計書（Web更新チェッカー 基本仕様・システム全体アーキテクチャ定義）
**Playwright によるメインコンテンツ検出と、リンク集合のハッシュ比較による更新検知**

---

## 1. 概要と基本方針

### 1.1 システム目的と対象範囲

監視対象Webページの「更新」を定期実行で検知し、更新があったページだけを利用者へメール通知する。ページ全体ではなく、ページ内で最も本文らしい領域（メインコンテンツ）を自動特定し、その領域のリンク集合が変化したかどうかで更新を判定する。広告・ナビゲーションなどの変動による誤検知を減らすことが主目的である。

- **対象範囲**: 次の機能を本書の対象とする。
  - 監視対象URLの一括スキャン（Fullスキャン、Quickスキャン）
  - 更新検知（リンク集合のSHA-256比較）
  - 更新ページのスクリーンショット取得（メール添付用、永続保存用）
  - 更新通知メールとエラー通知メールの送信
  - 閉域公開対応のWeb管理画面およびHTTP API（プロファイル別URL管理、手動スキャン起動・ジョブ履歴閲覧、`config.yaml` 編集、永続スクリーンショット閲覧、ログ末尾閲覧、`control-sync-ui` 状態同期連携）
  - SQLite（`data/web_cheacker.db`）による URL 監視状態・スキャンジョブ履歴・同期リレー用状態の管理。Web API とスキャンの CLI は、どちらも `SQLiteStateStore` を通して読み書きする（Web API なしでもスキャンできる）。旧 `cheacker_url.json` は、プロファイルごとに一度だけ取り込む
  - 検索結果ページの品質評価（SQS: Search Quality Score）。監視本流から分離した任意機能として `search_quality` パッケージに置く
  - Google検索結果の妥当性検証スクリプト（`search_quality/search_and_validate.py`。補助ツール）
- **対象外範囲**: 次は本書の対象外とする。
  - `cheacker_tool.html`（ローカル File System Access API 依存の旧独立HTML。#104 の認証付きWeb管理画面・HTTP API により置き換え・補完されたため、本システムの処理からは参照せず設計対象外とする）
  - `scripts/choice_content_experiment.py`（手動実行の実験コード。`pytest` にも収集されない）
  - 常駐スキャン・定期スケジューラ（定期起動はOSのタスク実行などに委ねる。Web API サーバーは運用者の操作受付用として常駐し、スキャンはオンデマンドで起動する）
- **利用者・外部システム**:

| 区分             | 名称                                      | 関わり方                                                                                             |
| :--------------- | :---------------------------------------- | :--------------------------------------------------------------------------------------------------- |
| 利用者           | 運用者（本ツールの設定者）                | CLI起動およびWeb管理画面（閉域VPN経由）からのプロファイル・URL・設定・スキャン・ログ管理、通知の受信 |
| 外部ネットワーク | Tailscale 閉域VPN（`tailscale serve` 等） | 運用者端末と Web API / UI サーバー間の閉域通信・TLS終端を担う（公開インターネットへ露出させない）    |
| 外部システム     | 監視対象Webサイト                         | Chromium経由でページ取得。`robots.txt` を事前確認する                                                |
| 外部システム     | Gmail SMTPサーバー                        | 通知メールの送信先（`smtp.gmail.com` ポート587、STARTTLS）                                           |
| 外部システム     | Google検索（補助ツールのみ）              | `search_quality/search_and_validate.py` が検索結果のURLを取得する                                    |
| 外部システム     | Hugging Faceモデル配布元                  | 品質評価の初回実行時に埋め込みモデルを取得する（`quality` 追加依存のみ）                             |

- **前提・制約**:
  - Python 3.10 以上。Windows での運用を主とし、`core.py` は Windows 上でイベントループポリシーを Proactor に設定する。
  - ブラウザは Chromium（Playwright）に限定する。
  - 通知手段はメールのみで、メールアカウントは Gmail を前提とする。
  - 永続データはローカルファイルと SQLite（`data/web_cheacker.db`、WAL モード）を併用する。監視 URL とスキャン結果の正本は SQLite の1つで、スキャンの CLI も SQLite を読み書きするため、Web API を使用しない CLI 単体運用ができる。旧 `cheacker_url.json` は取り込み元であり、各プロファイルで一度だけ読む。
  - SQLite のスキーマは版（`PRAGMA user_version`）と互換の印（`schema_meta`）を持つ。新しい DB は最新の形で作るが、版が古い DB は、運用者が移行のコマンド（`storage.migrate_cli`）で移行するまで開けない（ADR-005）。
  - Web 管理画面（`web/`）のビルドには Node.js（22 系想定）および `libs/control-sync-ui` サブモジュールのビルドが必要。ビルド成果物（`web/dist/`）は Python 側の `aiohttp` サーバーが静的配信する。
  - 本書は現行実装の挙動を記述する。ADR-004/005 で決定し、まだ実装していない方針は 1.4 にまとめる。
- **主要な非機能要件**: 値は現行実装の設定・定数から読み取った現状値であり、正式な合意値ではない。

| ID      | 区分         | 要件                                           | 目標値・基準（現行実装値）                                                                                                                                                                                                       | 測定方法・確認先                                                  | 正本                                                               |
| :------ | :----------- | :--------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------- | :----------------------------------------------------------------- |
| NFR-001 | 可用性       | 1URLの失敗で他URLの監視を止めない              | `process_url_async` の最上位で例外を記録して継続する                                                                                                                                                                             | 単体テスト、ログ確認                                              | [ADR-002](../adr/ADR-002_exception-handling-policy.md)、WCM-DD-001 |
| NFR-002 | 性能         | 同時スキャン数を設定で制御できる               | 既定2（`scan.worker_threads`）。ブラウザは1回の実行で1つ                                                                                                                                                                         | 実行ログ                                                          | WCM-DD-001                                                         |
| NFR-003 | 性能         | URLごとの処理時間を監視する                    | 既定60秒（`scan.timeout_per_url`）。超過は強制中断せず、エラー一覧へ記録する仕様。ページ読み込み1回あたりの待機時間は Full が最悪で約37秒、Quick が最悪で約15秒（最新ページへの追従などで読み込みが重なると60秒を超えうる。3.2） | エラー通知、ログ                                                  | WCM-DD-001                                                         |
| NFR-004 | 保全性       | スキャン結果・設定は後続処理や中断で失われない | スキャン直後に保存し、一時ファイル経由の置換（`.tmp` 置換 / `atomic_write_text`）で書き込む。Web API のジョブとURL状態は SQLite（WAL + `BEGIN IMMEDIATE`）で保護し、ジョブは持ち主の CLI が生きていることを示す時刻で見張り、止まったジョブは時間切れで `failed` にする（起動時の一括 `failed` はしない）               | 異常終了時のファイル・DB確認                                      | WCM-DS-001、WCM-DD-001                                             |
| NFR-005 | セキュリティ | 認証情報と管理画面を外部公開せず保護する       | `users/*/`（`mail.yaml` を含む）、`data/`（`web_cheacker.db` を含む）、`log/` は Git管理対象外。Web API は Tailscale 閉域＋フェイルクローズ Bearer 認証（`AuthConfig`）で保護し、`mail.yaml` は API 経由で返却・更新しない       | `.gitignore`、単体テスト                                          | 3.2、WCM-DS-001、ADR-003                                           |
| NFR-006 | 遵法・礼儀   | `robots.txt` で拒否されたURLへはアクセスしない | Full、Quick、スクリーンショットの各入口で確認する                                                                                                                                                                                | 単体テスト                                                        | WCM-DD-001                                                         |
| NFR-007 | 保守性       | 静的解析・型検査・テストをCIで実行する         | Python: Ruff（`E,F,W,I,BLE,B`）、Mypy、Pytest（`pytest-cov`、対象 `src/`、ブランチ込み、下限値未設定）。Web UI: TypeScript 型検査、Vitest、Vite ビルド                                                                           | `.github/workflows/ci-python.yml`、`.github/workflows/ci-web.yml` | 環境・開発基盤仕様書（未作成。作成まで `pyproject.toml` 等が実体） |
| NFR-008 | 監査性       | 実行ログを時刻付きファイルへ残す               | ファイル出力は `web-cheacker` ロガー（`web-cheackerV3.py`、`content_extractor/core.py`）に限定し、DEBUG以上、1ファイル10MB・5世代でローテーション。他モジュールのログは標準出力または標準loggingのみ                             | `log/` 配下                                                       | 3.2                                                                |

品質ゲートの実行条件・合格基準は環境・開発基盤仕様書を正本とする。同仕様書は未作成のため、作成後にNFR-007の正本欄を更新する。テストケースと実行結果は再掲しない。

NFR-004 のうち URL の変更とスキャン結果の保全は、監視 URL の正本を SQLite の1つにし、スキャンの CLI が結果の項目だけを URL の行ごとに書くことで満たす。以前は、SQLite と `cheacker_url.json` の2つの正本を、正本サーバーと CLI がそれぞれ全件で書き直し、変更が失われることがあった（#115。1.4 の D-2 で解消した）。

### 1.2 アーキテクチャ基本原則と課題解決

| #    | 課題・ボトルネック                                                                              | 優先度 | 解決方針・選定技術                                                                                                                                                                                              | 選定理由・トレードオフ                                                                                                                                                                                          | 担当コンポーネント    | 関連文書                        |
| :--- | :---------------------------------------------------------------------------------------------- | :----: | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :-------------------- | :------------------------------ |
| 1    | ページ全体の差分では広告・日付表示で毎回「更新」になる                                          |   高   | DOMをスコアリングしてメインコンテンツを特定し、その領域のリンク集合だけをハッシュ比較する                                                                                                                       | 本文らしさは位置・サイズ・リンク数・文字数のヒューリスティックで決める。精度は経験則に依存し、サイト構造変更に弱い                                                                                              | C-004、C-005          | WCM-DD-001                      |
| 2    | 毎回DOM全体を解析すると遅い                                                                     |   高   | Quickスキャン: 前回保存したCSSセレクタで対象領域だけを取得する。Fullスキャンは4日ごと、失敗時に実施                                                                                                             | 速度は上がるが、セレクタ陳腐化時は Full へ戻る往復が必要。Full の再実施間隔は固定値（4日未満）                                                                                                                  | C-003、C-004          | WCM-DD-001                      |
| 3    | 描画後に生成される要素を静的HTML取得では扱えない                                                |   高   | Playwright（Chromium）で描画後のDOMと座標を取得する                                                                                                                                                             | 取得コストは高いが、画面占有率など座標ベースの判定に必須                                                                                                                                                        | C-004                 | WCM-DD-001                      |
| 4    | 連番ページ（`page-N`）では最新ページが移動していく                                              |   中   | URL内のページ番号を検出し、ページ内リンクの最大番号のページへ最大3回まで追従する                                                                                                                                | 正規表現による判定のため、独自のURL規則には対応できない                                                                                                                                                         | C-004（web_type_chk） | WCM-DD-001                      |
| 5    | 1URLの失敗で全体が止まる、または結果を失う                                                      |   高   | URL単位で例外を隔離し、スキャン直後に保存する。失敗時は次回Fullスキャンを促す                                                                                                                                   | 最上位境界のみ広い例外捕捉を許可する（ADR-002）                                                                                                                                                                 | C-002、C-003          | ADR-002                         |
| 6    | 検索結果ページが「結果なし」でも更新扱いになる                                                  |   低   | 品質評価（SQS）で「結果なし」を判定する。埋め込みモデルを使うため任意の追加依存とする                                                                                                                           | 容量の大きい依存（`torch` 系）を既定インストールから外した。品質評価は `search_quality` へ分離し、監視本流とは未連携                                                                                            | C-006                 | WCM-DD-001                      |
| 7    | 外部端末からURL管理・設定・手動スキャンができず、`cheacker_url.json` の同時編集・上書きで変更が失われる（#115） |   高   | Tailscale閉域VPN＋フェイルクローズBearer認証付きの `aiohttp` Web API と React 管理画面（`@ops-ui/kit` / `@wcm/web-cheacker`）を提供し、SQLite（WAL + `BEGIN IMMEDIATE`）を、Web API とスキャンの CLI が共通で読み書きする（正本は SQLite の1つ） | `cheacker_tool.html` のローカルディレクトリ選択制約を解消し、`scan_jobs` で二重起動を防止する。Web API なしでも CLI がスキャンできるようにし、同期リレーは任意で `@csu/relay`（`libs/control-sync-ui`）を接続する設計とする | C-010、C-011、C-012   | ADR-003、WCM-DD-001、WCM-DS-001 |

### 1.3 本書のSSOT範囲と文書境界

- **本書の正本範囲**: `system_architecture`。システム全体の目的、アーキテクチャ、責務、境界、横断的な方針を定義する。
- **詳細設計との境界**: 関数契約、DTO、具体的な制御フロー、状態遷移条件、Web API エンドポイント契約は WCM-DD-001 を正本とする。
- **データ構造仕様との境界**: 永続化スキーマ（SQLite テーブルを含む）、保存状態、移行、原子書き込み、排他制御は WCM-DS-001 を正本とする。
- **外部インターフェース**: Web API（`/api/*`）は Tailscale 閉域網内で運用者自身の管理画面から利用する専用インターフェースであり、第三者システム向けの外部公開契約は無いため独立した IF/API 仕様書は作成しない。Web API 境界のセキュリティ・運用方針は 3.2 に、各エンドポイントの契約・認証仕様は WCM-DD-001 §3.11〜§3.12 に記載する。外部システム（Webサイト、SMTP、Google検索）との接続方針は 3.2 に記載し、個別の取り決めは WCM-DD-001 に記載する。
- **他文書との関係**: 要求・環境・運用・テスト・ADR・レビュー文書は、それぞれの `ssot_scope` を正本とし、本書の方針を上書きしない。
- **全体ルール**: 文書分類、Frontmatter、ライフサイクル、矛盾時の解決は [ドキュメントガバナンス](../README.md) を正本とする。

### 1.4 ADR-004/005 による移行方針（未実装）

[ADR-004](../adr/ADR-004_web-ui-data-ownership-and-change-notification.md) と [ADR-005](../adr/ADR-005_db-schema-migration-and-compatibility.md) で、複数の端末で管理画面を使うための設計を決めた（#117）。本節は、その決定のうち本書の範囲（全体方針、責務、依存の向き）に当たるものと、実装の作業との対応を示す。1.1〜1.3、2章、3章は現行実装のままとし、各作業の実装と同時に該当する節へ反映して、本節の行を消す。

ADR-004 2.2（認証なしの起動を認めない）と `screenshot.temporary_dir` の廃止は、ホットフィックスで実装済みであり、本書へ反映済みである（Rev.0.9）。D-1（スキーマの版管理・互換の印・移行）は実装済みで、1.1、2.2（C-010）、3.1、3.2 に反映した（Rev.0.11）。D-2（監視 URL の正本の一本化、#115）も実装済みで、1.1、1.2、2.1、2.2、3.1、3.2 に反映した（Rev.0.12）。D-3（設定の SQLite 化）も実装済みで、2.1、2.2、3.1、3.2 に反映した（Rev.0.13）。D-5（スキャンのジョブ管理）も実装済みで、2.1、3.1、3.2 に反映した（Rev.0.14）。取り消しは、失敗（`failed`）と区別する終了状態 `cancelled` にし、画面にも取り消しの操作を足した（取り消しの API までを D-5 で実装した）。D-7（管理用 CLI）も実装済みで、2.2（C-013）、3.1 に反映した（Rev.0.15）。

#### 業務データの正本と書き手（実装後の姿）

| データ                                | 正本                                               | 書き手                                                                                                                                               | 現行実装との差                                                                             |
| :------------------------------------ | :------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------- | :----------------------------------------------------------------------------------------- |
| スキャンのジョブ                      | SQLite（`scan_jobs`）                              | スキャンを実行する CLI。Web から起動したときは、正本サーバーが登録したジョブを CLI が引き継ぐ                                                        | なし（D-5 で実装した）。CLI の直接実行も `scan_jobs` に記録される                         |
| `mail.yaml`、ログ、スクリーンショット | ファイル                                           | 変更なし                                                                                                                                             | 変更なし                                                                                   |

#### 責務と依存の向きの変更

- C-002（スキャン CLI）が C-010（`SQLiteStateStore`）に依存するようになる。向きは C-002 → C-010 の一方向で、C-010 は C-002 を知らない。
- C-011（正本サーバー）は、`SQLiteStateStore` が書き込みと同じトランザクションの中で上げた版番号を読み、接続中の端末へ SSE で配る。配る処理は、ストアとジョブの処理から分ける。
- C-011 から `/api/relay-store/*` と `/relay` の中継を、C-012 から relay の部品（`@wcm/relay-server`、`libs/control-sync-ui`、`useControlSync`、`SyncStatusPill`）を削除する。
- 管理用 CLI を新しい入口として置き、Web API なしで URL、設定、ジョブ、DB の移行を扱う。

#### 実装の作業と、書き換える節

作業は #117 の「D. 実装」の並び順に D-1〜D-8 と呼ぶ。WCM-DS-001 §1.3 と WCM-DD-001 §1.4 も同じ番号を使い、各文書で書き換える節を示す。

| 作業 | 内容                            | 本書で書き換える節                                                           | 正本                     |
| :--- | :------------------------------ | :--------------------------------------------------------------------------- | :----------------------- |
| D-4  | 変更通知（SSE）                 | 1.1 対象範囲、2.1、2.2（C-011、C-012）                                       | ADR-004 2.5              |
| D-6  | relay の部品の削除              | 1.1、1.2 #7、2.1、2.2（C-010〜C-012）、3.1、4                                | ADR-004 2.3              |
| D-8  | Web API なしの運用手順          | 3.1（README とあわせて更新する）                                             | ADR-004 2.4              |

---

## 2. システム全体アーキテクチャとコンポーネント分離

### 2.1 全体構造とデータフロー (Mermaid アーキテクチャ図)

```mermaid
flowchart TD
    subgraph RemoteClient ["閉域リモートクライアント"]
        Browser["運用者ブラウザ<br/>(@wcm/web-cheacker + @ops-ui/kit)"]
        Tailscale["Tailscale 閉域VPN<br/>(tailscale serve / Tailnet)"]
    end

    subgraph WebLayer ["Web API・同期レイヤー"]
        WebAPI["Web API / 静的配信<br/>(src/web_api/server.py + auth.py)"]
        Relay["@csu/relay 同期リレー<br/>(libs/control-sync-ui / 任意)"]
        Storage["SQLiteStateStore<br/>(src/storage/sqlite_store.py)"]
    end

    subgraph Entry ["実行入口"]
        Bat["cheack.bat / コマンド起動"]
        Main["src/web-cheackerV3.py<br/>オーケストレーター"]
    end

    subgraph Core ["コア制御レイヤー"]
        User["User<br/>設定読込"]
        DM["DataManager<br/>URL状態の保持と保存"]
        Notif["NotificationManager<br/>通知可否判断"]
    end

    subgraph Extractor ["content_extractor パッケージ"]
        Facade["core.py<br/>Full / Quick"]
        Helpers["playwright_helpers.py<br/>ページ準備・robots・撮影"]
        Tree["make_tree.py + dom_treeSt.py<br/>DOMツリー化"]
        Scorer["scorer.py + dom_utils.py<br/>スコアリング・再評価"]
        WType["web_type_chk.py<br/>ページ種別・最新ページ追従"]
    end

    subgraph SearchQuality ["search_quality パッケージ 任意・本流から分離"]
        Quality["evaluate.py + quality_evaluator.py + relevance_scorer.py<br/>品質評価 SQS"]
    end

    subgraph Support ["補助モジュール"]
        Mail["mail<br/>SMTP送信"]
        Html["text_struct<br/>HTML本文生成"]
        Log["utils/setup_logger.py"]
        Util["utils/util_str.py<br/>utils/file_handler.py"]
    end

    subgraph Store ["ローカルストレージ"]
        DB[("data/web_cheacker.db<br/>urls, scan_jobs, profile_config, relay_*")]
        UserFiles[("users/名前/<br/>mail.yaml<br/>旧 cheacker_url.json・config.yaml 取り込み元")]
        Common[("users/config.yaml<br/>共通の設定")]
        Images[("users/名前/data/images")]
        Temp[("実行時一時ディレクトリ (wcm_temp_*)")]
        Dom[("data/ドメイン.json")]
        Logs[("log/")]
    end

    subgraph Ext ["外部システム"]
        Sites["監視対象サイト"]
        Smtp["Gmail SMTP"]
    end

    Browser -->|HTTPS / Bearer| Tailscale
    Tailscale -->|HTTP プロキシ| WebAPI
    Browser -.->|VITE_RELAY_URL 指定時| Relay
    WebAPI -->|認証検証 / API / SPA静的配信| Storage
    Storage <-->|WAL + BEGIN IMMEDIATE| DB
    Storage -.->|旧 cheacker_url.json・config.yaml を一度だけ取り込み| UserFiles
    Storage -->|共通の設定を毎回読む| Common
    WebAPI -->|画像取得| Images
    WebAPI -->|ログ末尾取得| Logs
    WebAPI -->|サブプロセス起動| Main

    Bat --> Main
    Main --> User
    Main --> DM
    Main --> Notif
    Main -->|URLごとに非同期実行| Facade
    Facade --> Helpers
    Facade --> Tree
    Facade --> Scorer
    Facade --> WType
    Quality -.->|抽出結果を利用 単体実行時のみ| Facade
    Helpers -->|描画取得・robots.txt| Sites
    Main -->|スクリーンショット| Helpers
    DM <-->|URL状態の読込・スキャン結果の行ごとの保存| Storage
    User -->|mail.yaml 読込| UserFiles
    User -->|設定を節ごとに解決| Storage
    Helpers --> Images
    Helpers --> Temp
    Facade --> Dom
    Notif --> Html
    Notif --> Mail
    Mail -->|STARTTLS| Smtp
    Main --> Log
```

図は静的な依存と主なデータの流れを示す。呼び出し順序と分岐条件は WCM-DD-001、保存形式は WCM-DS-001 を正本とする。なお `mail.yaml` は `User`（CLI・スキャンプロセス）のみが読み込み、Web API 経由での読み書き・返却は行わない。

実行時の大まかな流れは次のとおり。

- **CLI 単体実行の流れ（`src/web-cheackerV3.py`）**:
  1. 起動引数でユーザー名を決め、`SQLiteStateStore` を開いて、プロファイルの `config.yaml` があれば一度だけ取り込む（読めなければ終了コード 81 で止まる）。`User` が設定を節ごとに解決し（SQLite のプロファイルの行、無ければ共通の `users/config.yaml`）、必要なら `mail.yaml` を読み込む。
  2. 旧 `cheacker_url.json` があれば、プロファイルごとに一度だけ取り込む。続けて、スキャンのジョブを確保する。環境変数 `WCM_JOB_ID` があれば（正本サーバーが起動した場合）そのジョブを引き継ぎ、なければ（直接起動）`scan_jobs` に自分で登録する。同じプロファイルのスキャンがすでに実行中なら、実行中のジョブの ID を表示して終了コード 82、引き継げなければ終了コード 83 で終わる。別のスレッドで、30 秒ごとに生きていることを示す時刻を更新する。そのあと、`DataManager` が自分のプロファイルの URL と前回状態を読み込む。
  3. Chromium を1つ起動し、URLごとに非同期タスクを作る。同時実行数はセマフォで制限する。
  4. 各タスクは Quick または Full でメインコンテンツを取得し、リンク集合のハッシュを前回値と比較して状態を更新する。
  5. 全タスク完了後、結果を先に保存する。差分があるURLだけスクリーンショットを撮る。
  6. 画像ファイル名を状態へ反映して再保存し、メールを送る。メールを送る直前に、自分のジョブが `running` であることを確かめる。エラー一覧があれば条件に応じてエラー通知を送る。
  7. 終了するとき（成功・失敗・中断のいずれでも）、CLI 自身がジョブを `succeeded` または `failed` にする。取り消しや時間切れでジョブを失ったときは、結果を保存せず、メールを送らず、終了コード 83 で終わる。取り消されたジョブは `cancelled`、時間切れは `failed` になる。
- **Web 管理画面・API 経由の流れ（`src/web_api/server.py`）**:
  1. 運用者ブラウザが Tailscale 閉域経由で `web/dist/`（SPA）を取得し、パスワードまたは静的トークンで Bearer 認証を行う。
  2. URL 一覧の参照・追加・削除は `SQLiteStateStore` を通じて `urls` テーブルへ反映される（`cheacker_url.json` は書かない）。旧ファイルがあれば、最初の利用時に一度だけ取り込む。
  3. 設定の取得・保存は `SQLiteStateStore` を通じて `profile_config` テーブルへ反映される（`config.yaml` は書かない）。保存は、変えた節だけを節ごとの版番号付きで送る `PATCH` で行い、版番号が1つでも違えば何も保存せずに 409 を返す。
  4. 手動スキャン起動時は、旧ファイル（`cheacker_url.json`、`config.yaml`）の取り込みを確かめ（読めないファイルがあれば断る）、`scan_jobs` テーブルで同一プロファイルの二重実行を排他したうえで（時間切れのジョブは先に `failed` にする）、`src/web-cheackerV3.py` を、同じ DB を使うよう環境変数 `WCM_DB_PATH` を、登録したジョブを引き継ぐよう環境変数 `WCM_JOB_ID` を渡して、サブプロセスとして非同期実行する。スキャン結果とジョブの終了は CLI が DB へ直接書くため、終了後の再同期は無い。CLI が自分でジョブを終えずに終了したときだけ、正本サーバーが条件付きで `failed` にする。ジョブの一覧・取得の前には、時間切れのジョブを `failed` にする。実行中のジョブは、`POST /api/scans/{job_id}/cancel` で取り消せる（画面の「取り消し」から呼ぶ。取り消したジョブは `cancelled` になり、失敗とは区別される）。
  5. `VITE_RELAY_URL` が構成された場合は `@ops-ui/kit` の `useControlSync` を介して `@csu/relay` へ接続し、IndexedDB 永続化を伴う同期状態をヘッダに表示する（未設定時は API 直結モードで動作する）。

### 2.2 コンポーネント責務マッピング

| コンポーネントID | コンポーネント名                                                                                                         | 担当領域・主要責務                                                                                                                                                                                                                                                                 | 依存先・依存方向 / 公開インターフェース                                                                                                  | 関連詳細設計書                   |
| :--------------- | :----------------------------------------------------------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------- |
| C-001            | 実行入口（`cheack.bat`、`create_shortcut.py`）                                                                           | 仮想環境の有効化と `src/web-cheackerV3.py` の起動を行う。`create_shortcut.py` でも同内容のバッチを再生成できる                                                                                                                                                                     | C-002 を起動する。起動引数は `src/web-cheackerV3.py` の第1引数                                                                           | WCM-DD-001 §3.1                  |
| C-002            | オーケストレーター（`src/web-cheackerV3.py`）                                                                            | 実行全体の制御、URL単位のスキャン方針決定（Quick/Full）、保存、差分検知、スクリーンショット、通知の呼び出し                                                                                                                                                                        | C-003、C-004、C-005、C-007、C-008 に依存。公開I/Fは `main()` のみ（コマンド起動）                                                        | WCM-DD-001 §3.1〜3.3             |
| C-003            | 状態管理（`User`、`DataManager`）                                                                                        | ユーザープロファイル設定の節ごとの解決（`SQLiteStateStore` 経由）、URL状態の保持・更新・保存、差分検知                                                                                                                                                                                                        | C-010 と pandas に依存。C-002 から利用される                                                                                     | WCM-DD-001 §3.2、WCM-DS-001      |
| C-004            | コンテンツ抽出（`src/content_extractor`）                                                                                | ページ描画取得、DOMツリー化、メインコンテンツ特定、Quick/Fullスキャン、robots.txt確認、スクリーンショット                                                                                                                                                                          | Playwright、aiohttp、scipy、Pillow に依存。公開I/Fは `content_extractor/__init__.py` の `__all__`                                        | WCM-DD-001 §3.4〜3.7             |
| C-005            | 抽出ドメイン型（`dom_treeSt.py`）                                                                                        | ノード、座標、スコア、セレクタ、品質評価結果を保持するDTOの定義                                                                                                                                                                                                                    | 他の抽出モジュールから参照される。依存先なし                                                                                             | WCM-DD-001 §4                    |
| C-006            | 品質評価（`src/search_quality`: `evaluate.py`、`quality_evaluator.py`、`relevance_scorer.py`、`config.py`）              | 「結果なし」判定、結果アイテム定量化、関連性スコアとSQS算出                                                                                                                                                                                                                        | C-004、C-005 に依存（逆方向の依存は無い）。`scikit-learn`、`sentence-transformers` は任意依存。閾値は `src/search_quality/config/*.json` | WCM-DD-001 §3.8                  |
| C-007            | 通知（`NotificationManager`、`mail`、`text_struct`）                                                                     | 通知種別の可否判断、HTML本文の生成、SMTP送信。送信の実体は `src/mail/test_send_mail.py`（既存テスト・互換性維持のため現行モジュール名を継続）                                                                                                                                      | C-003 の設定に依存。外部SMTPへ接続する                                                                                                   | WCM-DD-001 §3.9                  |
| C-008            | 横断基盤（`src/utils`: `setup_logger.py`、`util_str.py`、`file_handler.py`）                                             | ロガー構成、パス・ファイルの自動作成、ドメイン別JSON保存                                                                                                                                                                                                                           | 全コンポーネントから利用される。依存先は標準ライブラリのみ                                                                               | WCM-DD-001 §3.10                 |
| C-009            | 検索妥当性検証（`src/search_quality/search_and_validate.py`）                                                            | Google検索結果の上位URLを品質評価にかけ、妥当なページを選別する補助ツール                                                                                                                                                                                                          | C-006（品質評価）に依存。監視本流とは独立して単体実行する                                                                                | WCM-DD-001 §3.8                  |
| C-010            | SQLite状態ストア（`src/storage/sqlite_store.py`）                                                                        | SQLite（`data/web_cheacker.db`）による URL 状態・スキャンジョブ排他/履歴・`@csu/relay` 用永続化（ルーム/イベント/冪等応答/重複除去）、旧 `cheacker_url.json` とプロファイルの `config.yaml` の一度だけの取り込み、プロファイルの設定の節ごとの解決と版番号付きの保存（一元定義 `config/config_schema.json` と `app_config.py` による検査）、スキャン結果の行ごとの更新、`atomic_write_text` による原子保存、スキーマの版管理・互換判定・移行（`migration.py`、`migrate_cli.py`） | 標準ライブラリ（`sqlite3`、`tempfile`）と PyYAML に依存。C-002、C-003、C-011、C-013 から利用される                                                                  | WCM-DD-001 §3.11、WCM-DS-001 §11 |
| C-011            | Web API・認証・中継プロキシ（`src/web_api/server.py`、`src/web_api/auth.py`）                                            | フェイルクローズ Bearer 認証（`AuthConfig`）、レート制限、REST API、`/api/relay-store/*` ストアブリッジ、`/relay/*` SSE対応リバースプロキシ、非同期スキャンジョブ起動と起動時リカバリ、画像・ログ配信、`web/dist/` SPA 静的配信                                                    | C-010、aiohttp に依存。サブプロセスとして C-002 を起動し、任意で `@wcm/relay-server` へ中継                                      | WCM-DD-001 §3.11〜3.12           |
| C-012            | Web管理UI・リレー（`web/packages/ops-ui-kit`、`web/apps/web-cheacker`、`web/apps/relay-server`、`libs/control-sync-ui`） | `@ops-ui/kit` 汎用運用UI、 `@wcm/web-cheacker` コンソール、および `@wcm/relay-server`（`AsyncRelayCore` + `HttpRelayStore`）による状態同期連携                                                                                                                                     | C-011（HTTP/Bearer・`/api/relay-store/*`）および `/relay` 経由で接続。成果物は `web/dist/`・`web/apps/*/dist/` へ出力                    | WCM-DD-001 §3.13                 |
| C-013            | 管理用 CLI（`src/storage/admin_cli.py`、`scripts/admin.sh`、`scripts/admin.bat`） | Web API なしで、URL の一覧・追加・削除、設定の表示・変更・共通の設定へ戻す、プロファイルの DB のデータの削除、ジョブの取り消し、DB の移行、前の版へ戻すための書き出しと取り込み直しを行う運用者向けの入口。スキャンの CLI（C-002）とは別で、`User` は使わない | C-010（`SQLiteStateStore`、`migrate_cli`）に依存する一方向。C-002、C-011 を呼ばない。公開I/Fは `main()`（コマンド起動） | WCM-DD-001 §3.14 |

依存は監視本流が C-002 → C-003/C-004/C-007/C-008、Web 管理系が C-012 → C-011 → C-010（およびサブプロセス経由で C-002）、管理用 CLI が C-013 → C-010 の一方向で、循環はない。`search_quality` から `content_extractor` への一方向の依存だけがあり、逆はない。Python アプリケーションのソースはすべて `src/` 配下に置き、各パッケージはトップレベルのパッケージ（`content_extractor`、`search_quality`、`mail`、`text_struct`、`utils`、`storage`、`web_api`）として解決される。そのため `src/` が import パスに含まれることを前提とする（スクリプトとして起動する場合は `src/` が自動で先頭に入り、Web API モジュール起動時は `PYTHONPATH=src` または `uv run` 環境下のパス設定を用い、テストでは `pyproject.toml` の `pythonpath` で担保する）。

---

## 3. 動作前提およびシステム境界

### 3.1 実行前提環境

- **対応OS**: Windows を主とする。CI は Linux（Python / Node.js）で実行される。`core.py` の Proactor 設定は Windows 限定の処理である。
- **ランタイム要件**: Python 3.10 以上（`pyproject.toml` の `requires-python`）。Web UI ビルド時のみ Node.js（CI は 22 系）と `libs/control-sync-ui` サブモジュールが必要。
- **依存管理・パッケージマネージャーの正本**: Python は `pyproject.toml` と `uv.lock`（`uv` 推奨）。手順は [python_setup.md](../setup/python_setup.md) と [dependency_management.md](../setup/dependency_management.md)。Web UI は `web/package.json`（npm workspaces）および `libs/control-sync-ui/package.json`。
- **外部依存ツール**: Chromium（`playwright install` で導入）。品質評価を使う場合のみ `quality` 追加依存（`scikit-learn`、`sentence-transformers`）が必要。閉域リモート公開には Tailscale（必要に応じ `tailscale serve`）を使用する。
- **実行エントリポイントと運用起動**:
  - **CLI 単体実行**: `python src/web-cheackerV3.py <ユーザー名>`（省略時 `jav`）。相対パス（`users/`、`log/`、`data/`）はカレントディレクトリ基準で解決されるため、プロジェクトルートで実行する（メール用一時画像は OS 一時ディレクトリ配下へ実行ごとに生成・削除）。Web API や環境変数は不要。URL の状態とスキャン結果は SQLite（`data/web_cheacker.db`。環境変数 `WCM_DB_PATH` で変更できる）に読み書きし、設定も、この DB から節ごとに解決する。旧 `cheacker_url.json` とプロファイルの `config.yaml` があれば、プロファイルごとに一度だけ取り込む（取り込んだあとは、ファイルを書き換えても反映されない）。DB のスキーマの版が古いときは終了コード 78、取り込み元の旧ファイルが読めないときは終了コード 81、同じプロファイルのスキャンがすでに実行中のときは終了コード 82、ジョブを失った（取り消し・時間切れ）ときは終了コード 83 で終了する。直接起動した CLI も `scan_jobs` に記録されるため、OS のタスクと Web からの起動を、同じプロファイルで重ねても、後から起動した側が終了コード 82 で止まる。
  - **Web UI ビルド（UI 同梱配信時）**: サブモジュール（`npm --prefix libs/control-sync-ui ci && npm --prefix libs/control-sync-ui run build`）を事前ビルドした上で、`npm --prefix web run build` により `web/dist/` を生成する（`aiohttp` が `web/dist/index.html` を検出して SPA を配信する）。
  - **Web API サーバー起動**: `PYTHONPATH=src python -m web_api.server --host 127.0.0.1 --port 8080`（既定ホスト `127.0.0.1`、ポート `8080`、ベースディレクトリ `.`）。閉域公開時は実行マシンをスリープさせない運用とし、`tailscale serve` 等でループバック上のサーバーを Tailnet へ公開する。DB のスキーマの版が古いときは、移行のコマンドを案内して終了コード 78 で終了する。
  - **DB スキーマの移行**: 版が古い DB は、Web API サーバーと OS の定期タスク（スキャン）を止めてから、プロジェクトのルートで `PYTHONPATH=src python -m storage.migrate_cli --db data/web_cheacker.db` を実行して移行する。`--dry-run` で内容だけを確かめられる。移行のあと、`users/*/cheacker_url.json` と `users/*/config.yaml` を一度だけ取り込む（読めないファイルがあれば終了コード 81）。バックアップは `data/` に作られる（Git 管理外）。未終了のスキャンジョブがあるときは、確かめたうえで `--confirm-fail-running-jobs` を付ける。
  - **管理用 CLI（Web API なしの運用）**: プロジェクトのルートで `PYTHONPATH=src python -m storage.admin_cli <コマンド>`（ラッパーは `scripts/admin.sh`、`scripts/admin.bat`）。URL の一覧・追加・削除（`url`）、設定の表示・変更・共通の設定へ戻す（`config`）、プロファイルの DB のデータの削除（`profile delete-data`）、ジョブの一覧と取り消し（`job`）、DB の移行（`migrate`。`storage.migrate_cli` へ引数をそのまま渡す）、前の版へ戻すための書き出し（`export`）と取り込み直し（`import`）を行う。破壊的な操作（`profile delete-data`、`import`）は確認を求め、実行中のジョブがあれば断る。`import` は、置き換える前に DB のバックアップを取る。終了コードは 78〜83 を再利用し、84〜87 を足す（WCM-DD-001 §3.1）。
- **必要な設定・環境変数**:
  - **設定ファイル**: `users/<名前>/mail.yaml`（`notification.type=email` の場合に必須。`none` の場合は不要）、共通の `users/config.yaml`（任意）。プロファイルの `users/<名前>/config.yaml` は旧版の取り込み元で、最初の一度だけ DB へ取り込む（以後は DB が正本。設定の変更は Web 管理画面、または Web API なしの管理用 CLI の `config set` から行う）。
  - **Web API 認証環境変数（`AuthConfig`）**: `WCM_AUTH_TOKEN`（静的 Bearer トークン）、`WCM_AUTH_PASSWORD`（平文ログインパスワード）または `WCM_AUTH_PASSWORD_HASH`（`pbkdf2_sha256$...` 形式のハッシュ推奨）の少なくとも1つが常に必須（未設定時は例外送出で起動拒否＝フェイルクローズ）。再起動を跨いで署名付きトークンを維持する場合は `WCM_TOKEN_SECRET` を固定設定する（未設定時は起動ごとに乱数生成され、再起動で既発行トークンが失効する）。有効期限は `WCM_TOKEN_TTL_SECONDS`（既定 `86400` 秒、最小 `60` 秒）。
  - **UI 接続・同期設定（任意）**: ビルド時環境変数 `VITE_API_BASE_URL`（未指定時は同一オリジン）、`VITE_RELAY_URL`（`@csu/relay` 接続先。未指定時はリレー無効の API 直結モード）。
- **品質目標・品質ゲート**: NFR-007 を参照。実行条件と合格基準は環境・開発基盤仕様書（未作成）を正本とする。

### 3.2 安全回路・システム境界方針

- **外部アクター・外部システム**: 1.1 の表のとおり。インターネットからの直接接続は受け付けず、Tailscale 閉域網内の運用者端末のみが Web API / 管理UI へ到達する構成を基本とする（ADR-003）。
- **入出力と信頼境界**:
  - 信頼できない入力は、監視対象サイトのHTML・テキスト・リンク、`robots.txt`、Google検索結果のURLである。
  - Web API への入力（プロファイル名、URL、画像/ログのファイル名、設定の保存ボディ（節ごとの版番号と値）、Bearer トークン、ログインパスワード）はサーバー側で必ず検証する。プロファイル名は `[A-Za-z0-9_-]{1,64}` かつ予約名 `sample` 除外、URL は `http`/`https` かつ制御文字禁止、ファイル名はディレクトリ区切りや `..` を禁止し `is_relative_to` でルート外アクセスを遮断する。
  - 設定の Web API 経由の保存は `scan` / `notification` / `screenshot` の3節のみ許可し、値の型・範囲・選択肢を一元定義（`config/config_schema.json`）で検査する（CLI と共有）。`mail.yaml` は Web API から一切読み書き・返却しない。
  - メール本文へ埋め込むURLと文字列は、テンプレートの自動エスケープを通し、リンク化するURLは `http`/`https` で制御文字を含まないものに限る。エラー通知の文言は HTML エスケープする。
  - 利用者が管理する設定ファイル（`mail.yaml`、`config.yaml`）と、取り込み元の旧 `cheacker_url.json` は信頼するが（旧ファイルは、`http` / `https` でない URL を取り込まない）、YAML は `safe_load` で読み込む。
- **認証・認可境界**:
  - **Web API**: アプリケーション層でフェイルクローズの Bearer 認証（`AuthConfig`）を適用し、`GET /api/health`、`POST /api/auth/login`、および静的配信ルート以外の全 `/api/*` へ有効な Bearer トークンを要求する。ログイン失敗時はクライアント単位のレート制限（5回/60秒、失敗時0.5秒待機、超過時 `429 Retry-After`）を行う。
  - **ブラウザ側トークン保持**: `@ops-ui/kit` の `localStorage`（`createLocalTokenStore`）を使用する。Tailscale 閉域 VPN 内の個人運用を前提に許容し、静的 HTML フォールバック応答には `X-Content-Type-Options: nosniff` を付与する（将来の多人数・公開運用時は `sessionStorage` または `HttpOnly` Cookie 方式へ見直す。ADR-003）。
  - **CLI・メール送信**: CLI 単体起動自体に認証はない。Gmail への認証は `mail.yaml` のアカウントとアプリパスワードで行う。権限不足や認証失敗時の個別処理は無く、例外として扱われる（通知送信の失敗で実行全体が異常終了し得る。詳細は WCM-DD-001 §3.9）。
- **タイムアウトと再試行制御**:
  - ページ取得は、`domcontentloaded` 待機10秒、`body` 待機10秒、ネットワークアイドル待機15秒（超過時は警告のみで続行）。
  - Quickスキャンは、ページ遷移10秒、セレクタ出現待機5秒。
  - `make_tree` は、単体既定（`wait_for_load=True`）ではネットワークアイドルを最大30秒待つが、Fullスキャン・Quickスキャンからの呼び出しでは `wait_for_load=False` を指定するため重複待機は発生しない。
  - Fullスキャンのページ読み込み1回あたりの待機時間は、最悪で 10 + 10 + 15（ページ準備）+ 2（スクロール後の待機）= 約37秒、Quickスキャンは 10 + 5 = 約15秒となり、単発実行は `scan.timeout_per_url` の既定値（60秒）内に収まる。
  - 1URLの所要時間は、次の待機が加わるため、上の値より長くなり 60秒を超えうる。
    - 最新ページへの追従（DD §3.4 手順5）: Fullを最大3回呼び直すため、Fullだけで最大4回分（約2.5分）になる。
    - Quickの失敗: Quick（約15秒）のあとにFullが続く。`page_changer` 種別では、Fullが2回走ることもある（DD §3.3 規則8）。
    - `robots.txt` の取得: オリジンごとに最初の1回だけ、最大10秒かかる。
  - 所要時間は、処理の完了後にだけ `scan.timeout_per_url` と比較してエラー記録する仕様であり、途中で打ち切られることはない。
  - `robots.txt` の取得は10秒。取得できない場合は許可として扱う。
  - スクリーンショットは、ページ遷移30秒、最大3回の試行、試行間隔2秒。
  - ページ種別がページ番号URLの場合の再帰追従は最大3回。
  - メインコンテンツの再評価ループは最大5回。
  - 通知送信（SMTP）に再試行・タイムアウト設定は無い。
- **排他制御・競合防止**:
  - **Web API / SQLite 経由**: `data/web_cheacker.db`（WAL モード、`busy_timeout=5000`）上で `BEGIN IMMEDIATE` トランザクションを使用し、旧ファイルの取り込み、設定の保存（節ごとの版番号を同じトランザクションで確かめ、違えば `409 Conflict`）、スキャン結果の保存、および `scan_jobs` による同一プロファイルの二重スキャン起動防止（実行中があれば、Web は `409 Conflict`、CLI は終了コード 82）を保証する。同じプロファイルの未終了のジョブは、DB の部分一意インデックスでも1件に限る。
  - **スキャンの CLI（`DataManager`）**: 状態の保持は `DataManager` 内の DataFrame で行い、保存のときは、変わった行のスキャン結果の項目だけを、`SQLiteStateStore` を通して、自分のジョブの ID を付けて URL の行ごとに書く（`BEGIN IMMEDIATE`。ジョブが `running` であることを同じトランザクションで確かめ、そうでなければ何も書かない）。全件を書き直さないので、スキャン中に追加された URL は残り、削除された URL は戻らない。ジョブはスキャンの CLI が持つ。CLI は、生きていることを示す時刻を30秒ごとに更新し、一定の時間（180秒）更新のないジョブは止まったものとみなして、次にジョブを登録する側や正本サーバーが、条件付きの更新で `failed` にする。ジョブの終了と取り消しも条件付きの更新で、すでに終わったジョブは上書きしない。`robots.txt` の取得はオリジンごとのロックで重複取得を防ぐ。
- **失敗時保全契約**:
  - プロファイルの設定、URL の状態とスキャン結果は、SQLite のトランザクション（失敗時は ROLLBACK）で書くため、中断しても更新前の内容が残る。設定の保存は、版番号が1つでも違えば何も書かない。
  - Web API サーバーは、起動時に未終了（`queued` / `running`）の `scan_jobs` をまとめて `failed` にはしない（持ち主の CLI が動いている場合があるため）。止まったジョブは、生きていることを示す時刻の時間切れで `failed` になり、永続的なロックは残らない。シャットダウン時は、実行中のバックグラウンドタスクをキャンセルし、起動した CLI を終わらせて、未終了のジョブだけを条件付きで `failed` にする（Windows では CLI の終了処理が動かないため、この更新で片づく）。
  - 取り消し・時間切れでジョブを失ったスキャンの CLI は、結果を保存せず、通知のメールを送らず、終了コード 83 で終わる。取り消しても止まらない場合は、30 秒後に強制的に終える。
  - DB のスキーマの移行は、`BEGIN IMMEDIATE` の中で、バックアップ、移行、版と互換の印の更新を行い、失敗したときは `ROLLBACK` して DB を移行前のまま残す。互換でない DB と、版が古い DB は、開かずに止まる（ADR-005）。
  - スキャン結果は、スクリーンショットや通知より先に保存する。
  - URLのスキャンが失敗した場合は、次回のFullスキャンを促すためセレクタ一覧とFullスキャン日時を消去する。ハッシュと更新日時は保持するため、失敗しても更新扱いにはならない。
  - 失敗内容はエラー一覧とログに残し、設定が有効ならエラー通知メールで利用者へ知らせる。
- **機密情報・監査ログ方針**:
  - `users/*/`（ユーザープロファイル。`mail.yaml` の認証情報を含む）、`data/`（`data/web_cheacker.db` を含む）、`log/`、`/src/mail/mail.yaml`、`web/dist/`、`web/node_modules/` は Git管理対象外とする。リポジトリへ置くのは `.sample` のみ。
  - `mail.yaml` は平文でパスワード（Gmailアプリパスワード）を保持する。ファイル権限による保護は実装していないため、Web API 非公開および Git 除外で保護する。
  - ログへ `mail.yaml` や `WCM_AUTH_*` / `WCM_TOKEN_SECRET` 等の認証情報は出力しない。スキャンログには監視対象URL、DataFrame全体（URLとハッシュ等）、抽出セレクタが出力される。

---

## 4. 基本設計における変更管理方針

- **拡張時のルール**:
  - 監視本流の制御は C-002、ページ解析は C-004 に置き、C-004 から C-002・C-003・C-007 へは依存しない（逆方向の依存を作らない）。
  - Web 管理層（C-011 / C-012）は C-010（`SQLiteStateStore`）およびサブプロセス境界の C-002 を利用し、抽出コア（C-004）の内部へ直接依存しない。`mail.yaml` の認証情報は Web API へ露出させない。
  - フロントエンドの汎用UI部品（認証ゲート、APIクライアント、設定エディタ、ジョブパネル、ログビューア、`control-sync-ui` 連携）は `@ops-ui/kit` に置き、Web更新チェッカー固有の画面・API呼び出し・設定スキーマは `@wcm/web-cheacker` に分離する。
  - 外部サイトへアクセスする処理は、`robots.txt` の確認を経由する。新しい取得経路を追加する場合も同じ確認を入れる。ただし、監視本流から独立した補助ツール `search_quality/search_and_validate.py` は例外とし、Googleの検索ページを `robots.txt` の確認なしで開く。
  - 新しい通知手段を追加する場合は C-007 に閉じ込め、`notification.type` で切り替える。
  - 1URLの失敗が全体へ波及しないよう、URL単位の境界以外では広い例外捕捉を使わない（ADR-002）。
- **仕様の決定権 (SSOT)**: 基本設計方針は本書を正本とし、具象シグネチャ・状態遷移・Web API エンドポイント契約は WCM-DD-001、永続化スキーマは WCM-DS-001 を正本とする。文書全体の分類・ライフサイクルは [ドキュメントガバナンス](../README.md) を参照する。
- **変更影響の確認方法**: コンポーネント間の責務や境界を変える場合は、本書 → WCM-DD-001 → WCM-DS-001 の順に更新する。永続化形式を変える場合は WCM-DS-001 を先に更新し、移行方針を決めてから実装する。判断理由が将来必要になる変更は ADR を作成する。
- **移行中の作業の反映**: 1.4 の作業（D-1〜D-8）の PR では、実装と同時に本書、WCM-DD-001、WCM-DS-001 の対象の節を書き換え、各文書の移行方針の表から該当する行を消す。

---

## 5. 作成完了チェック

- [x] 対象範囲・対象外範囲・利用者・前提を記入した。
- [x] 主要な非機能要件を表に記入し、各要件に目標値・測定方法・正本を設定した（品質ゲートは参照のみ）。
- [x] `document_role`、`ssot_scope`、`status`、`owner` をFrontmatterへ設定した。
- [x] 課題ごとに優先度、選定理由、トレードオフ、担当、関連文書を記入した。
- [x] Mermaid図を実際の構成へ置換した。
- [x] 全コンポーネントの責務、依存方向、公開インターフェース、詳細設計書リンクを記入した。
- [x] 実行環境、依存管理の正本、品質目標と品質ゲートの参照先を記入した（環境・開発基盤仕様書は未作成と明記）。
- [x] 外部システム、信頼境界、認証・認可、失敗時保全を記入した。
- [x] 未置換の雛形プレースホルダ、サンプル固有名が残っていない。

---

## 6. 改訂履歴 (Change Log)

| 版数     | 改訂日     | 変更者 | 変更内容・変更理由 (Why)                                                                                                                                                                                                                                                      |
| :------- | :--------- | :----- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Rev.0.1  | 2026-11-24 | xzyozi | 既存実装（develop 7f5d248）から逆起こしして新規作成。設計書が未整備だったため                                                                                                                                                                                                 |
| Rev.0.2  | 2026-11-24 | xzyozi | develop へ統合した src 配下への移行と品質評価の分離（search_quality）、utils 集約、未使用コード削除、カバレッジ計測に合わせて構成・パスを更新                                                                                                                                 |
| Rev.0.3  | 2026-11-24 | xzyozi | レビュー指摘に基づき、実装と食い違っていた記述（ログ出力先、タイムアウトの合計、起動用バッチ、ロック、robots.txt の例外）を現状の動作に修正。対応の検討は #92 で管理                                                                                                          |
| Rev.0.4  | 2026-11-24 | xzyozi | レビュー指摘に基づき、タイムアウトの最悪値を「ページ読み込み1回あたり」と明確にし、読み込みが重なる場合の待機時間を追記。Rev.0.2 の「未使用コード削除」は一部のみで、残りは #92 Q-005 で管理していることを明記                                                                |
| Rev.0.5  | 2026-11-26 | xzyozi | #99（#92 グループB）に基づき、タイムアウト比較・ログ出力対象・補助ツールの robots.txt 例外・通知モジュール名・cheack.bat の記述を現行実装仕様として確定                                                                                                                       |
| Rev.0.6  | 2026-11-26 | xzyozi | #89 に伴い、`make_tree` の重複 `networkidle` 待機解消（Full/Quick で `wait_for_load=False`）に合わせて待機時間最悪値を更新                                                                                                                                                    |
| Rev.0.7  | 2026-11-29 | xzyozi | #104（ADR-003）に伴い、`cheacker_tool.html` の後継としての Web管理画面（`@ops-ui/kit`・`@wcm/web-cheacker`）・`aiohttp` Web API・フェイルクローズ Bearer 認証・Tailscale 閉域公開・`@csu/relay` 連携・SQLite 状態管理を全体構成・コンポーネント責務・運用前提・境界方針へ反映 |
| Rev.0.8  | 2026-12-01 | xzyozi | #112 の `mail.yaml` 任意化（`notification.type` が `email` の場合のみ読込）に伴う設計書の改訂履歴を追記。あわせてメール通知の有効判定を `User.email_enabled` に集約し、`notification` が null など dict 以外でも起動時に落ちないよう変更                                      |
| Rev.0.9  | 2026-12-02 | xzyozi | 一時画像保存先を実行ごとの隔離ディレクトリ（`wcm_temp_*`）へ変更し、`web_api.server` から無認証起動オプションを削除して常時フェイルクローズ化                                                                                                                                 |
| Rev.0.10 | 2026-12-03 | xzyozi | #117（ADR-004/005 の承認）に伴い、未実装の移行方針を 1.4 に追加した（正本と書き手、依存の向き、作業 D-1〜D-8 と書き換える節）。NFR-004 が #115 により満たされない場合があることと、変更管理方針に作業の反映手順を追記。本文の現行実装の記述は変えていない                     |
| Rev.0.11 | 2026-12-03 | xzyozi | #117 D-1（ADR-005）の実装に伴い、SQLite のスキーマの版管理と移行を 1.1 の前提、2.2（C-010）、3.1 の運用手順、3.2 の失敗時保全契約へ反映。1.4 から D-1 を削除                                                                                                                  |
| Rev.0.12 | 2026-12-03 | xzyozi | #117 D-2（#115、ADR-004 2.4）の実装に伴い、監視 URL の正本を SQLite の1つにし、スキャンの CLI も `SQLiteStateStore` を通して結果の項目だけを URL の行ごとに書く、旧 `cheacker_url.json` は一度だけ取り込む、という構成を 1.1、1.2、2.1、2.2（C-010）、3.1、3.2 へ反映。NFR-004 の注記を更新し、1.4 から D-2 と業務データ表の監視 URL の行を削除 |
| Rev.0.13 | 2026-12-04 | xzyozi | #117 D-3（ADR-004 2.4）の実装に伴い、プロファイルの設定の正本を SQLite の節ごとの行にし、スキャンの CLI と正本サーバーが同じ一元定義（`config/config_schema.json`）で検査する、プロファイルの `config.yaml` は一度だけ取り込む、保存は版番号付きの `PATCH`、という構成を 2.1、2.2（C-003、C-010、C-011）、3.1、3.2 へ反映。1.4 から D-3 と業務データ表の設定の行を削除 |
| Rev.0.14 | 2026-12-04 | xzyozi | #117 D-5（ADR-004 2.6）の実装に伴い、スキャンのジョブの持ち主を CLI にした。2.1 の流れ（ジョブの確保と終了、Web からの起動と取り消し）、3.1 の終了コード 82・83、3.2 の排他制御（部分一意インデックス、生きていることを示す時刻と時間切れ、条件付きの更新）と失敗時保全契約（起動時の一括 `failed` の廃止、ジョブを失った CLI の動き）、NFR-004 を改め、1.4 から D-5 を削除。「CLI の直接実行は `scan_jobs` に記録されない」という記述を解消 |
| Rev.0.15 | 2026-12-07 | xzyozi | #117 D-7（ADR-004 2.4）の実装に伴い、管理用 CLI（C-013）を 2.2 に追加し、3.1 に実行エントリポイントと、設定の変更手段（Web API なしの管理用 CLI）を反映した。1.4 から D-7 を削除 |
| Rev.0.16 | 2026-12-07 | xzyozi | スキャンの取り消しを、失敗（`failed`）と区別する終了状態 `cancelled` にし、画面に取り消しの操作を足したことを、2.1 の流れ（CLI の終了、Web からの取り消し）に反映した。frontmatter の version を、改版履歴に合わせて 0.16 にした |
| Rev.0.17 | 2026-12-07 | xzyozi | #117 D-3 の PUT 削除に伴い、3.1 の設定の取得・保存の記述から、非推奨だった `PUT` を除いた（保存は `PATCH` だけ） |
