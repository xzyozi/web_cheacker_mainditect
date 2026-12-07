"""スキャンの CLI（web-cheackerV3.py）と管理用の CLI（storage.admin_cli）の終了コードの一覧（1か所で管理する）。

OS のタスクの記録で原因を見分けられるよう、番号は重ねない。
0 は成功、1 と 2 は Python が使う（未処理の例外・引数の誤り）。
"""

from __future__ import annotations

# スキーマの版が古い。移行のコマンドを流すまで開けない（ADR-005）
EXIT_MIGRATION_REQUIRED = 78
# DB の互換の印がこのコードの版を上回る、または互換の印がない
EXIT_SCHEMA_INCOMPATIBLE = 79
# 運用者の確認が必要な状態（未終了のジョブなど）のため、移行を始めずに止めた
EXIT_MIGRATION_BLOCKED = 80
# 取り込み元の cheacker_url.json または config.yaml を読めない
EXIT_URL_FILE_UNREADABLE = 81
# 同じプロファイルのスキャンがすでに実行中（ADR-004 2.6）
EXIT_SCAN_ALREADY_RUNNING = 82
# ジョブを失った（取り消された、または時間切れで failed にされた）。結果の保存と通知をせずに終わる（ADR-004 2.6）
EXIT_JOB_LOST = 83

# 以下は管理用の CLI（storage.admin_cli、ADR-004 2.4）が使う。82（実行中のジョブがある）、81（読めない取り込み元）、
# 78〜80（スキーマ）は上の値を再利用する。
# 引数・値の検査に合わない（プロファイル名、URL、設定の節・項目・値）
EXIT_ADMIN_INVALID_INPUT = 84
# 対象が見つからない（プロファイルのディレクトリ、URL、ジョブ、取り込むファイル）、またはジョブがすでに終わっている
EXIT_ADMIN_NOT_FOUND = 85
# 状態のため断った（URL の重複、未取り込みのファイルが残っている、書き出し先に同名のファイルがある、設定の競合）
EXIT_ADMIN_REFUSED = 86
# 確認のプロンプトで承認されなかった（何も変更していない）
EXIT_ADMIN_ABORTED = 87
