"""管理用の CLI（storage.admin_cli、ADR-004 2.4、#117 D-7）のテスト。

各サブコマンドの正常系・異常系、終了コード、確認のプロンプト、実行中のジョブの拒否、
書き出しと取り込み直し（バックアップ・版番号・`.imported` の上書き）を、実際の SQLite（一時ディレクトリ）で確かめる。
"""

import builtins
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest
import yaml

from storage import SQLiteStateStore, admin_cli, exit_codes, migrate_cli
from storage.app_config import default_section
from storage.migration import BASELINE_STATEMENTS

PROFILE = "jav"


class _Env:
    """プロジェクトのルート（users/jav 付き）と、その DB を持つテスト用の環境。"""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.profile_dir = base / "users" / PROFILE
        self.profile_dir.mkdir(parents=True)
        self.db = base / "data" / "web_cheacker.db"

    @property
    def store(self) -> SQLiteStateStore:
        return SQLiteStateStore(self.db)

    def run(self, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
        capsys.readouterr()
        code = admin_cli.main(["--base-dir", str(self.base), *argv])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def config_rows(self, profile: str = PROFILE) -> dict[str, tuple[str | None, int]]:
        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute(
                "SELECT section, value_json, revision FROM profile_config WHERE profile = ?", (profile,)
            ).fetchall()
        return {section: (value, revision) for section, value, revision in rows}

    def sequence_value(self) -> int:
        with closing(sqlite3.connect(self.db)) as conn:
            return int(conn.execute("SELECT value FROM revision_sequence WHERE id = 1").fetchone()[0])

    def make_version_0_db(self) -> None:
        """版を記録する前の形の DB（移行が必要）を作る。"""
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db)) as conn:
            for statement in BASELINE_STATEMENTS:
                conn.execute(statement)
            conn.commit()

    def backups(self) -> list[Path]:
        return sorted(self.db.parent.glob(f"{self.db.name}.bak-*"))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Env:
    monkeypatch.delenv("WCM_DB_PATH", raising=False)
    return _Env(tmp_path / "proj")


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch):
    """確認のプロンプトへの答えを差し込む。呼ばれた回数を返す関数を持つ。"""

    def _set(reply: str | None) -> list[str]:
        asked: list[str] = []

        def fake_input(prompt: str = "") -> str:
            asked.append(prompt)
            if reply is None:
                raise EOFError
            return reply

        monkeypatch.setattr(builtins, "input", fake_input)
        return asked

    return _set


def _job_of(store: SQLiteStateStore, job_id: str) -> dict:
    job = store.get_job(job_id)
    assert job is not None
    return job


def _write_config_yaml(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _write_url_json(path: Path, records: list) -> None:
    path.write_text(json.dumps(records), encoding="utf-8")


# ----------------------------------------------------------------------
# 終了コード
# ----------------------------------------------------------------------


def test_exit_codes_are_distinct_and_reuse_existing_values():
    names = [name for name in dir(exit_codes) if name.startswith("EXIT_")]
    values = [getattr(exit_codes, name) for name in names]
    assert len(values) == len(set(values))
    assert exit_codes.EXIT_SCAN_ALREADY_RUNNING == 82
    assert exit_codes.EXIT_URL_FILE_UNREADABLE == 81
    assert {
        exit_codes.EXIT_ADMIN_INVALID_INPUT,
        exit_codes.EXIT_ADMIN_NOT_FOUND,
        exit_codes.EXIT_ADMIN_REFUSED,
        exit_codes.EXIT_ADMIN_ABORTED,
    } == {84, 85, 86, 87}


# ----------------------------------------------------------------------
# 共通: プロファイル名・DB の場所・古い DB
# ----------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["../x", "a b", "sample", "x" * 65, ""])
def test_invalid_profile_name_is_rejected_before_any_change(env: _Env, capsys, bad: str):
    code, _out, err = env.run(capsys, "url", "list", "--profile", bad)
    assert code == exit_codes.EXIT_ADMIN_INVALID_INPUT
    assert "プロファイル名が不正" in err
    assert not env.db.exists()


def test_missing_profile_directory_is_not_found_for_url_and_config(env: _Env, capsys):
    for argv in (
        ("url", "list"),
        ("url", "add", "https://example.com/"),
        ("config", "show"),
        ("config", "set", "scan.worker_threads=3"),
        ("config", "reset"),
    ):
        code, _out, err = env.run(capsys, *argv, "--profile", "ghost")
        assert code == exit_codes.EXIT_ADMIN_NOT_FOUND, argv
        assert "ディレクトリ" in err


def test_db_path_uses_option_then_environment_then_base_dir(env: _Env, tmp_path: Path, monkeypatch, capsys):
    explicit = tmp_path / "explicit.db"
    assert admin_cli.main(["--base-dir", str(env.base), "--db", str(explicit), "job", "list"]) == 0
    assert explicit.exists()
    assert not env.db.exists()

    from_env = tmp_path / "from_env.db"
    monkeypatch.setenv("WCM_DB_PATH", str(from_env))
    assert admin_cli.main(["--base-dir", str(env.base), "job", "list"]) == 0
    assert from_env.exists()
    assert not env.db.exists()

    monkeypatch.delenv("WCM_DB_PATH")
    assert admin_cli.main(["--base-dir", str(env.base), "job", "list"]) == 0
    assert env.db.exists()


def test_old_schema_db_is_refused_with_migration_exit_code(env: _Env, capsys):
    env.make_version_0_db()
    code, _out, err = env.run(capsys, "url", "list", "--profile", PROFILE)
    assert code == exit_codes.EXIT_MIGRATION_REQUIRED
    assert "migrate" in err


# ----------------------------------------------------------------------
# url
# ----------------------------------------------------------------------


def test_url_add_list_delete(env: _Env, capsys):
    code, out, _err = env.run(capsys, "url", "list", "--profile", PROFILE)
    assert code == 0
    assert "登録されていません" in out

    assert env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)[0] == 0
    assert env.run(capsys, "url", "add", "  https://example.com/b  ", "-p", PROFILE)[0] == 0

    code, out, _err = env.run(capsys, "url", "list", "-p", PROFILE)
    lines = out.strip().splitlines()
    assert [line.split("\t")[1] for line in lines] == ["https://example.com/a", "https://example.com/b"]

    code, out, _err = env.run(capsys, "url", "list", "-p", PROFILE, "--json")
    assert [row["url"] for row in json.loads(out)] == ["https://example.com/a", "https://example.com/b"]

    code, out, _err = env.run(capsys, "url", "delete", "https://example.com/a", "-p", PROFILE)
    assert code == 0
    assert [row["url"] for row in env.store.list_urls(PROFILE)] == ["https://example.com/b"]


def test_url_add_duplicate_is_refused_and_invalid_is_rejected(env: _Env, capsys):
    assert env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)[0] == 0
    code, _out, err = env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    assert code == exit_codes.EXIT_ADMIN_REFUSED
    assert "already registered" in err

    for bad in ("ftp://example.com/", "not a url", "https://exa\x01mple.com/"):
        code, _out, err = env.run(capsys, "url", "add", bad, "-p", PROFILE)
        assert code == exit_codes.EXIT_ADMIN_INVALID_INPUT, bad
    assert len(env.store.list_urls(PROFILE)) == 1


def test_url_delete_missing_is_not_found(env: _Env, capsys):
    code, _out, err = env.run(capsys, "url", "delete", "https://example.com/none", "-p", PROFILE)
    assert code == exit_codes.EXIT_ADMIN_NOT_FOUND
    assert "登録されていません" in err


def test_url_commands_only_touch_the_given_profile(env: _Env, capsys):
    other = env.base / "users" / "other"
    other.mkdir()
    env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    env.run(capsys, "url", "add", "https://example.com/other", "-p", "other")
    env.run(capsys, "url", "delete", "https://example.com/other", "-p", PROFILE)
    assert [row["url"] for row in env.store.list_urls("other")] == ["https://example.com/other"]


def test_url_list_imports_legacy_file_once_and_renames_it(env: _Env, capsys):
    _write_url_json(env.profile_dir / "cheacker_url.json", [{"url": "https://example.com/legacy", "run_code": "x"}])
    code, out, _err = env.run(capsys, "url", "list", "-p", PROFILE)
    assert code == 0
    assert "https://example.com/legacy" in out
    assert (env.profile_dir / "cheacker_url.json.imported").is_file()
    assert not (env.profile_dir / "cheacker_url.json").exists()


def test_unreadable_legacy_url_file_exits_81(env: _Env, capsys):
    (env.profile_dir / "cheacker_url.json").write_text("{broken", encoding="utf-8")
    code, _out, err = env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    assert code == exit_codes.EXIT_URL_FILE_UNREADABLE
    assert "cheacker_url.json" in err
    assert env.store.list_urls(PROFILE) == []


# ----------------------------------------------------------------------
# config
# ----------------------------------------------------------------------


def test_config_show_defaults_and_json(env: _Env, capsys):
    code, out, _err = env.run(capsys, "config", "show", "-p", PROFILE)
    assert code == 0
    assert "[scan] 出どころ: default、版番号: なし" in out
    assert "worker_threads: 2" in out
    assert "enabled: false" in out

    code, out, _err = env.run(capsys, "config", "show", "-p", PROFILE, "--section", "scan", "--json")
    shown = json.loads(out)
    assert list(shown["sections"]) == ["scan"]
    assert shown["sections"]["scan"] == {
        "source": "default",
        "revision": None,
        "value": {"worker_threads": 2, "timeout_per_url": 60},
    }

    code, _out, err = env.run(capsys, "config", "show", "-p", PROFILE, "--section", "nope")
    assert code == exit_codes.EXIT_ADMIN_INVALID_INPUT
    assert "許可していません" in err


def test_config_set_updates_items_across_sections_with_typed_values(env: _Env, capsys):
    code, out, _err = env.run(
        capsys,
        "config",
        "set",
        "-p",
        PROFILE,
        "scan.worker_threads=4",
        "scan.timeout_per_url=30.5",
        "notification.type=email",
        "notification.notify_on_error=TRUE",
        "screenshot.email_width=640",
    )
    assert code == 0
    assert "worker_threads = 4" in out
    assert "notify_on_error = true" in out

    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["scan"].value == {"worker_threads": 4, "timeout_per_url": 30.5}
    assert resolved.sections["notification"].value == {"type": "email", "notify_on_error": True}
    # 触れていない項目は、既定値で補って節の行に書く
    assert resolved.sections["screenshot"].value == {"enabled": False, "email_width": 640, "permanent_width": 1920}
    assert set(env.config_rows()) == {"scan", "notification", "screenshot"}

    # 整数で書いた number 項目は整数のまま
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.timeout_per_url=45")
    value = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml").sections["scan"].value
    assert value["timeout_per_url"] == 45
    assert isinstance(value["timeout_per_url"], int)


def test_config_set_assigns_new_revisions_from_the_shared_sequence(env: _Env, capsys):
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3", "notification.type=email")
    first = env.config_rows()
    assert set(first) == {"scan", "notification"}  # 触れていない節は行を作らない
    assert first["scan"][1] != first["notification"][1]
    assert env.sequence_value() == max(first["scan"][1], first["notification"][1])

    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=5")
    second = env.config_rows()
    assert second["scan"][1] > first["notification"][1]
    assert second["notification"] == first["notification"]


@pytest.mark.parametrize(
    "assignment",
    [
        "scan.worker_threads=0",
        "scan.worker_threads=99",
        "scan.worker_threads=abc",
        "scan.worker_threads=1.5",
        "scan.timeout_per_url=nan",
        "notification.type=sms",
        "notification.notify_on_error=yes",
        "screenshot.enabled=1",
        "scan.unknown=1",
        "mail.type=email",
        "scan.worker_threads",
        "worker_threads=2",
        "=2",
        ".x=2",
    ],
)
def test_config_set_rejects_invalid_input_and_changes_nothing(env: _Env, capsys, assignment: str):
    code, _out, err = env.run(capsys, "config", "set", "-p", PROFILE, "notification.type=email", assignment)
    assert code == exit_codes.EXIT_ADMIN_INVALID_INPUT
    assert err.strip()
    assert not env.db.exists() or env.config_rows() == {}


def test_config_set_rejects_duplicate_item(env: _Env, capsys):
    code, _out, err = env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=2", "scan.worker_threads=3")
    assert code == exit_codes.EXIT_ADMIN_INVALID_INPUT
    assert "重複" in err


def test_config_set_is_one_transaction_and_rolls_back_on_failure(env: _Env, monkeypatch):
    store = env.store
    original = SQLiteStateStore._write_config_section
    calls: list[str] = []

    def flaky(self, conn, profile, section, value, now):
        calls.append(section)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return original(self, conn, profile, section, value, now)

    monkeypatch.setattr(SQLiteStateStore, "_write_config_section", flaky)
    with pytest.raises(RuntimeError, match="boom"):
        store.update_config_items(
            PROFILE, {"scan": {"worker_threads": 3}, "notification": {"type": "email"}}, env.base / "c.yaml"
        )
    assert calls == ["scan", "notification"]
    assert env.config_rows() == {}
    assert env.sequence_value() == 0


def test_config_set_builds_on_common_config_value(env: _Env, capsys):
    _write_config_yaml(env.base / "users" / "config.yaml", {"notification": {"type": "email", "notify_on_error": True}})
    code, out, _err = env.run(capsys, "config", "show", "-p", PROFILE, "--section", "notification")
    assert "出どころ: common" in out
    assert "type: email" in out

    env.run(capsys, "config", "set", "-p", PROFILE, "notification.notify_on_error=false")
    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["notification"].source == "profile"
    assert resolved.sections["notification"].value == {"type": "email", "notify_on_error": False}


def test_config_reset_returns_sections_to_common_and_keeps_rows_with_new_revisions(env: _Env, capsys):
    _write_config_yaml(env.base / "users" / "config.yaml", {"scan": {"worker_threads": 8}})
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3", "notification.type=email")
    before = env.config_rows()

    code, out, _err = env.run(capsys, "config", "reset", "-p", PROFILE, "--section", "scan")
    assert code == 0
    assert "scan" in out
    after = env.config_rows()
    assert after["scan"][0] is None
    assert after["scan"][1] > max(before["scan"][1], before["notification"][1])
    assert after["notification"] == before["notification"]

    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["scan"].source == "common"
    assert resolved.sections["scan"].value == {"worker_threads": 8}
    assert resolved.sections["notification"].source == "profile"

    code, out, _err = env.run(capsys, "config", "reset", "-p", PROFILE)
    assert code == 0
    assert env.config_rows()["notification"][0] is None
    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["notification"].source == "default"


def test_config_reset_without_overrides_changes_nothing(env: _Env, capsys):
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3")
    env.run(capsys, "config", "reset", "-p", PROFILE)
    sequence = env.sequence_value()
    code, out, _err = env.run(capsys, "config", "reset", "-p", PROFILE)
    assert code == 0
    assert "変更はありません" in out
    assert env.sequence_value() == sequence


def test_config_reset_rejects_unknown_section(env: _Env, capsys):
    code, _out, err = env.run(capsys, "config", "reset", "-p", PROFILE, "--section", "mail")
    assert code == exit_codes.EXIT_ADMIN_INVALID_INPUT
    assert "許可していません" in err


def test_config_commands_import_legacy_config_before_changing(env: _Env, capsys):
    _write_config_yaml(env.profile_dir / "config.yaml", {"scan": {"worker_threads": 6}})
    code, _out, _err = env.run(capsys, "config", "set", "-p", PROFILE, "screenshot.enabled=true")
    assert code == 0
    assert (env.profile_dir / "config.yaml.imported").is_file()
    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["scan"].value == {"worker_threads": 6}
    assert resolved.sections["notification"].value == {"type": "none", "notify_on_error": False}


# ----------------------------------------------------------------------
# profile delete-data
# ----------------------------------------------------------------------


def _seed(env: _Env, capsys) -> None:
    env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    env.run(capsys, "url", "add", "https://example.com/b", "-p", PROFILE)
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3", "notification.type=email")
    store = env.store
    job = store.try_create_running_job(PROFILE, "cli")
    store.finish_job_if_running(job["id"], "succeeded", exit_code=0)


def test_delete_data_removes_data_keeps_revision_rows_and_does_not_rewind(env: _Env, capsys):
    _seed(env, capsys)
    env.run(capsys, "url", "add", "https://example.com/other", "-p", PROFILE)
    other = env.base / "users" / "other"
    other.mkdir()
    env.run(capsys, "url", "add", "https://example.com/o", "-p", "other")
    before = env.config_rows()
    sequence_before = env.sequence_value()

    code, out, _err = env.run(capsys, "profile", "delete-data", "-p", PROFILE, "--yes")
    assert code == 0
    assert "URL 3 件" in out

    assert env.store.list_urls(PROFILE) == []
    assert env.store.list_jobs(PROFILE) == []
    after = env.config_rows()
    assert set(after) == set(before)
    assert all(value is None for value, _rev in after.values())
    assert all(after[s][1] > before[s][1] for s in before)
    assert min(rev for _v, rev in after.values()) > sequence_before
    assert env.sequence_value() == max(rev for _v, rev in after.values())
    # 他のプロファイルには触れない
    assert [row["url"] for row in env.store.list_urls("other")] == ["https://example.com/o"]
    # 設定は共通の設定・既定値へ戻る
    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["scan"].source == "default"


def test_delete_data_works_without_profile_directory(env: _Env, capsys):
    env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    env.profile_dir.rmdir()
    code, _out, _err = env.run(capsys, "profile", "delete-data", "-p", PROFILE, "--yes")
    assert code == 0
    assert env.store.list_urls(PROFILE) == []


def test_delete_data_refused_while_a_job_is_running(env: _Env, capsys):
    _seed(env, capsys)
    running = env.store.try_create_running_job(PROFILE, "cli")
    rows_before = env.config_rows()

    code, _out, err = env.run(capsys, "profile", "delete-data", "-p", PROFILE, "--yes")
    assert code == exit_codes.EXIT_SCAN_ALREADY_RUNNING
    assert running["id"] in err
    assert len(env.store.list_urls(PROFILE)) == 2
    assert env.config_rows() == rows_before
    assert _job_of(env.store, running["id"])["status"] == "running"


def test_delete_data_ignores_a_job_that_timed_out(env: _Env, capsys, monkeypatch):
    _seed(env, capsys)
    running = env.store.try_create_running_job(PROFILE, "cli")
    monkeypatch.setattr("storage.sqlite_store.JOB_TTL_SECONDS", -1.0)
    code, _out, _err = env.run(capsys, "profile", "delete-data", "-p", PROFILE, "--yes")
    assert code == 0
    assert env.store.get_job(running["id"]) is None  # 履歴も消える


def test_delete_data_declined_prompt_changes_nothing(env: _Env, capsys, answer):
    _seed(env, capsys)
    rows_before = env.config_rows()
    for reply in ("n", "", "no", None):
        asked = answer(reply)
        code, _out, err = env.run(capsys, "profile", "delete-data", "-p", PROFILE)
        assert code == exit_codes.EXIT_ADMIN_ABORTED, reply
        assert len(asked) == 1
        assert "何も変更していません" in err
        assert len(env.store.list_urls(PROFILE)) == 2
        assert len(env.store.list_jobs(PROFILE)) == 1
        assert env.config_rows() == rows_before


@pytest.mark.parametrize("reply", ["y", "Y", "yes"])
def test_delete_data_accepted_prompt_deletes(env: _Env, capsys, answer, reply: str):
    _seed(env, capsys)
    answer(reply)
    code, _out, _err = env.run(capsys, "profile", "delete-data", "-p", PROFILE)
    assert code == 0
    assert env.store.list_urls(PROFILE) == []


def test_delete_data_yes_skips_prompt(env: _Env, capsys, answer):
    _seed(env, capsys)
    asked = answer("n")
    assert env.run(capsys, "profile", "delete-data", "-p", PROFILE, "-y")[0] == 0
    assert asked == []


def test_delete_data_with_nothing_to_delete_does_not_prompt(env: _Env, capsys, answer):
    asked = answer("n")
    code, out, _err = env.run(capsys, "profile", "delete-data", "-p", PROFILE)
    assert code == 0
    assert "データはありません" in out
    assert asked == []


def test_delete_data_warns_about_leftover_unimported_files(env: _Env, capsys):
    env.store.add_url(PROFILE, "https://example.com/a")  # 旧ファイルを取り込まない経路で DB に入れる
    _write_config_yaml(env.profile_dir / "config.yaml", {"scan": {"worker_threads": 1}})
    code, _out, err = env.run(capsys, "profile", "delete-data", "-p", PROFILE, "--yes")
    assert code == 0
    assert "config.yaml" in err
    assert "残っています" in err
    assert env.store.list_urls(PROFILE) == []
    assert (env.profile_dir / "config.yaml").is_file()  # delete-data はファイルに触れない


# ----------------------------------------------------------------------
# job
# ----------------------------------------------------------------------


def test_job_cancel_marks_running_job_cancelled(env: _Env, capsys):
    store = env.store
    job = store.try_create_running_job(PROFILE, "cli")
    code, out, _err = env.run(capsys, "job", "cancel", job["id"])
    assert code == 0
    assert "取り消しました" in out
    current = _job_of(store, job["id"])
    assert current["status"] == "cancelled"
    assert "cancelled" in current["error_message"]
    assert store.touch_job(job["id"]) is False


def test_job_cancel_unknown_or_finished_job(env: _Env, capsys):
    store = env.store
    code, _out, err = env.run(capsys, "job", "cancel", "no-such-job")
    assert code == exit_codes.EXIT_ADMIN_NOT_FOUND
    assert "見つかりません" in err

    job = store.try_create_running_job(PROFILE, "cli")
    store.finish_job_if_running(job["id"], "succeeded", exit_code=0)
    code, _out, err = env.run(capsys, "job", "cancel", job["id"])
    assert code == exit_codes.EXIT_ADMIN_NOT_FOUND
    assert "すでに終了" in err
    assert _job_of(store, job["id"])["status"] == "succeeded"


def test_job_list_shows_ids_and_filters_by_profile(env: _Env, capsys):
    (env.base / "users" / "other").mkdir()
    store = env.store
    first = store.try_create_running_job(PROFILE, "cli")
    second = store.try_create_running_job("other", "web")
    code, out, _err = env.run(capsys, "job", "list")
    assert code == 0
    assert first["id"] in out
    assert second["id"] in out
    code, out, _err = env.run(capsys, "job", "list", "-p", "other")
    assert first["id"] not in out
    assert second["id"] in out
    assert env.run(capsys, "job", "list", "-p", "../x")[0] == exit_codes.EXIT_ADMIN_INVALID_INPUT


# ----------------------------------------------------------------------
# migrate
# ----------------------------------------------------------------------


def test_migrate_passes_arguments_through_and_fills_db_and_base_dir(env: _Env, monkeypatch):
    seen: list[list[str]] = []

    def fake_main(argv: list[str]) -> int:
        seen.append(list(argv))
        return 7

    monkeypatch.setattr(migrate_cli, "main", fake_main)

    assert admin_cli.main(["--base-dir", str(env.base), "migrate", "--dry-run", "--confirm-fail-running-jobs"]) == 7
    assert seen[-1] == [
        "--db",
        str(env.base / "data" / "web_cheacker.db"),
        "--base-dir",
        str(env.base),
        "--dry-run",
        "--confirm-fail-running-jobs",
    ]

    admin_cli.main(["migrate", "--db", "x.db", "--base-dir=y"])
    assert seen[-1] == ["--db", "x.db", "--base-dir=y"]

    admin_cli.main(["--db", "g.db", "migrate", "--", "--dry-run"])
    assert seen[-1][:2] == ["--db", "g.db"]
    assert seen[-1][-1] == "--dry-run"


def test_migrate_runs_real_migrate_cli(env: _Env, capsys):
    code, _out, err = env.run(capsys, "migrate", "--dry-run")
    assert code == 1  # DB がない（migrate_cli の既存の動作）
    assert "エラー" in err

    SQLiteStateStore(env.db)  # DB を作る
    code, out, _err = env.run(capsys, "migrate", "--dry-run")
    assert code == 0
    assert "移行は不要" in out


def test_migrate_upgrades_old_db_and_other_commands_then_work(env: _Env, capsys):
    env.make_version_0_db()
    assert env.run(capsys, "url", "list", "-p", PROFILE)[0] == exit_codes.EXIT_MIGRATION_REQUIRED
    code, _out, _err = env.run(capsys, "migrate")
    assert code == 0
    assert env.run(capsys, "url", "list", "-p", PROFILE)[0] == 0


# ----------------------------------------------------------------------
# export
# ----------------------------------------------------------------------


def test_export_writes_json_and_full_config_yaml(env: _Env, capsys, tmp_path: Path):
    _write_config_yaml(env.base / "users" / "config.yaml", {"screenshot": {"enabled": True, "email_width": 300}})
    env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=5", "notification.type=email")
    store = env.store
    store.update_scan_results(
        PROFILE,
        [
            {
                "id": store.list_urls(PROFILE)[0]["id"],
                "run_code": "2026-01-01T00:00:00Z",
                "result_vl": "abc",
                "css_selector_list": ["main", "article"],
                "web_page_type": "plane",
                "image_filename": "a.png",
            }
        ],
    )

    out_dir = tmp_path / "exported" / "nested"
    code, out, _err = env.run(capsys, "export", "-p", PROFILE, str(out_dir))
    assert code == 0
    assert "import" in out

    records = json.loads((out_dir / "cheacker_url.json").read_text(encoding="utf-8"))
    assert records == [
        {
            "url": "https://example.com/a",
            "run_code": "2026-01-01T00:00:00Z",
            "result_vl": "abc",
            "updated_datetime": "",
            "full_scan_datetime": "",
            "css_selector_list": ["main", "article"],
            "web_page_type": "plane",
            "image_filename": "a.png",
        }
    ]
    config = yaml.safe_load((out_dir / "config.yaml").read_text(encoding="utf-8"))
    assert list(config) == ["scan", "notification", "screenshot"]
    assert config["scan"] == {"worker_threads": 5, "timeout_per_url": 60}
    assert config["notification"] == {"type": "email", "notify_on_error": False}
    # 共通の設定の節は、有効な値（共通の値 + 既定値）で書く
    assert config["screenshot"] == {"enabled": True, "email_width": 300, "permanent_width": 1920}

    for name in ("cheacker_url.json", "config.yaml"):
        raw = (out_dir / name).read_bytes()
        assert b"\r" not in raw
        assert raw.endswith(b"\n")
        raw.decode("utf-8")


def test_export_of_an_unused_profile_writes_defaults_for_all_sections(env: _Env, capsys, tmp_path: Path):
    code, _out, _err = env.run(capsys, "export", "-p", PROFILE, str(tmp_path / "o"))
    assert code == 0
    assert json.loads((tmp_path / "o" / "cheacker_url.json").read_text(encoding="utf-8")) == []
    config = yaml.safe_load((tmp_path / "o" / "config.yaml").read_text(encoding="utf-8"))
    assert config["scan"] == {"worker_threads": 2, "timeout_per_url": 60}
    assert config["notification"] == {"type": "none", "notify_on_error": False}
    assert config["screenshot"] == {"enabled": False, "email_width": 500, "permanent_width": 1920}


@pytest.mark.parametrize("leftover", ["config.yaml", "cheacker_url.json"])
def test_export_refuses_when_unimported_file_remains(env: _Env, capsys, tmp_path: Path, leftover: str):
    env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    (env.profile_dir / leftover).write_text("{}" if leftover.endswith("json") else "scan: {}\n", encoding="utf-8")
    code, _out, err = env.run(capsys, "export", "-p", PROFILE, str(tmp_path / "o"))
    assert code == exit_codes.EXIT_ADMIN_REFUSED
    assert leftover in err
    assert not (tmp_path / "o").exists()


def test_export_allows_already_imported_files(env: _Env, capsys, tmp_path: Path):
    _write_config_yaml(env.profile_dir / "config.yaml", {"scan": {"worker_threads": 7}})
    env.run(capsys, "config", "show", "-p", PROFILE)  # 取り込んで .imported にする
    assert (env.profile_dir / "config.yaml.imported").is_file()
    code, _out, _err = env.run(capsys, "export", "-p", PROFILE, str(tmp_path / "o"))
    assert code == 0
    config = yaml.safe_load((tmp_path / "o" / "config.yaml").read_text(encoding="utf-8"))
    assert config["scan"]["worker_threads"] == 7


def test_export_refuses_to_overwrite_without_force(env: _Env, capsys, tmp_path: Path):
    out_dir = tmp_path / "o"
    assert env.run(capsys, "export", "-p", PROFILE, str(out_dir))[0] == 0
    (out_dir / "cheacker_url.json").write_text("keep", encoding="utf-8")
    code, _out, err = env.run(capsys, "export", "-p", PROFILE, str(out_dir))
    assert code == exit_codes.EXIT_ADMIN_REFUSED
    assert "--force" in err
    assert (out_dir / "cheacker_url.json").read_text(encoding="utf-8") == "keep"

    assert env.run(capsys, "export", "-p", PROFILE, str(out_dir), "--force")[0] == 0
    assert json.loads((out_dir / "cheacker_url.json").read_text(encoding="utf-8")) == []


# ----------------------------------------------------------------------
# import（取り込み直し）
# ----------------------------------------------------------------------


def test_import_replaces_data_backs_up_and_assigns_new_revisions(env: _Env, capsys, answer):
    env.run(capsys, "url", "add", "https://example.com/old", "-p", PROFILE)
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3")
    rows_before = env.config_rows()
    sequence_before = env.sequence_value()

    _write_url_json(
        env.profile_dir / "cheacker_url.json",
        [
            {"url": "https://example.com/new1", "result_vl": "h1", "css_selector_list": ["a"]},
            {"url": "https://example.com/new2"},
            {"url": "https://example.com/new2"},
            {"url": "ftp://bad.example.com/"},
            "not an object",
        ],
    )
    _write_config_yaml(env.profile_dir / "config.yaml", {"scan": {"worker_threads": 9}})
    # 前回の .imported は上書きされる
    (env.profile_dir / "cheacker_url.json.imported").write_text("old", encoding="utf-8")
    (env.profile_dir / "config.yaml.imported").write_text("old", encoding="utf-8")

    asked = answer("y")
    code, out, _err = env.run(capsys, "import", "-p", PROFILE)
    assert code == 0
    assert len(asked) == 1
    assert "今の DB: URL 1 件" in out
    assert "URL 2 件" in out  # 取り込む件数: 有効で重複なし

    assert [row["url"] for row in env.store.list_urls(PROFILE)] == [
        "https://example.com/new1",
        "https://example.com/new2",
    ]
    assert env.store.list_urls(PROFILE)[0]["result_vl"] == "h1"
    assert env.store.list_urls(PROFILE)[0]["css_selector_list"] == ["a"]

    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["scan"].value == {"worker_threads": 9}
    assert resolved.sections["notification"].value == {"type": "none", "notify_on_error": False}
    assert resolved.sections["screenshot"].value == {"enabled": False, "email_width": 500, "permanent_width": 1920}
    rows_after = env.config_rows()
    assert set(rows_after) == {"scan", "notification", "screenshot"}
    assert all(rev > sequence_before for _v, rev in rows_after.values())
    assert rows_after["scan"][1] > rows_before["scan"][1]
    assert env.sequence_value() == max(rev for _v, rev in rows_after.values())

    # ファイルは .imported になり、前回の .imported は上書きされる
    assert not (env.profile_dir / "cheacker_url.json").exists()
    assert not (env.profile_dir / "config.yaml").exists()
    assert "new1" in (env.profile_dir / "cheacker_url.json.imported").read_text(encoding="utf-8")
    assert "worker_threads: 9" in (env.profile_dir / "config.yaml.imported").read_text(encoding="utf-8")
    assert not list(env.profile_dir.glob("*.imported.1"))

    # 取り込みの記録がある（次にスキャンなどが使っても、もう一度取り込まない）
    assert env.store.import_url_file_once(PROFILE, env.profile_dir / "cheacker_url.json").status == "already_imported"


def test_import_backup_holds_the_data_before_replacement(env: _Env, capsys):
    env.run(capsys, "url", "add", "https://example.com/old", "-p", PROFILE)
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3")
    _write_url_json(env.profile_dir / "cheacker_url.json", [{"url": "https://example.com/new"}])

    assert env.backups() == []
    code, out, _err = env.run(capsys, "import", "-p", PROFILE, "--yes")
    assert code == 0
    backups = env.backups()
    assert len(backups) == 1
    assert str(backups[0]) in out

    with closing(sqlite3.connect(backups[0])) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert [row[0] for row in conn.execute("SELECT url FROM urls WHERE profile = ?", (PROFILE,))] == [
            "https://example.com/old"
        ]
        assert conn.execute("SELECT COUNT(*) FROM profile_config WHERE profile = ?", (PROFILE,)).fetchone()[0] == 1


def test_import_declined_prompt_changes_nothing(env: _Env, capsys, answer):
    env.run(capsys, "url", "add", "https://example.com/old", "-p", PROFILE)
    _write_url_json(env.profile_dir / "cheacker_url.json", [{"url": "https://example.com/new"}])
    _write_config_yaml(env.profile_dir / "config.yaml", {"scan": {"worker_threads": 9}})
    rows_before = env.config_rows()
    urls_before = env.store.list_urls(PROFILE)

    for reply in ("n", "", None):
        asked = answer(reply)
        code, _out, err = env.run(capsys, "import", "-p", PROFILE)
        assert code == exit_codes.EXIT_ADMIN_ABORTED, reply
        assert len(asked) == 1
        assert "何も変更していません" in err
        assert env.store.list_urls(PROFILE) == urls_before
        assert env.config_rows() == rows_before
        assert env.backups() == []
        assert (env.profile_dir / "cheacker_url.json").is_file()
        assert (env.profile_dir / "config.yaml").is_file()


def test_import_refused_while_a_job_is_running_without_backup_or_rename(env: _Env, capsys):
    env.run(capsys, "url", "add", "https://example.com/old", "-p", PROFILE)
    running = env.store.try_create_running_job(PROFILE, "cli")
    _write_url_json(env.profile_dir / "cheacker_url.json", [{"url": "https://example.com/new"}])

    code, _out, err = env.run(capsys, "import", "-p", PROFILE, "--yes")
    assert code == exit_codes.EXIT_SCAN_ALREADY_RUNNING
    assert running["id"] in err
    assert [row["url"] for row in env.store.list_urls(PROFILE)] == ["https://example.com/old"]
    assert env.backups() == []
    assert (env.profile_dir / "cheacker_url.json").is_file()


def test_import_without_files_is_not_found(env: _Env, capsys):
    code, _out, err = env.run(capsys, "import", "-p", PROFILE, "--yes")
    assert code == exit_codes.EXIT_ADMIN_NOT_FOUND
    assert "ファイルがありません" in err
    assert env.backups() == []


def test_import_unreadable_file_exits_81_and_changes_nothing(env: _Env, capsys):
    env.run(capsys, "url", "add", "https://example.com/old", "-p", PROFILE)
    (env.profile_dir / "config.yaml").write_text("scan: [unclosed", encoding="utf-8")
    code, _out, err = env.run(capsys, "import", "-p", PROFILE, "--yes")
    assert code == exit_codes.EXIT_URL_FILE_UNREADABLE
    assert "config.yaml" in err
    assert [row["url"] for row in env.store.list_urls(PROFILE)] == ["https://example.com/old"]
    assert env.backups() == []
    assert (env.profile_dir / "config.yaml").is_file()


def test_import_with_only_config_file_keeps_urls(env: _Env, capsys):
    env.run(capsys, "url", "add", "https://example.com/keep", "-p", PROFILE)
    _write_config_yaml(env.profile_dir / "config.yaml", {"notification": {"type": "email", "notify_on_error": True}})
    code, out, _err = env.run(capsys, "import", "-p", PROFILE, "--yes")
    assert code == 0
    assert "cheacker_url.json はないため、URL は変えません" in out
    assert [row["url"] for row in env.store.list_urls(PROFILE)] == ["https://example.com/keep"]
    resolved = env.store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    assert resolved.sections["notification"].value == {"type": "email", "notify_on_error": True}


def test_import_with_only_url_file_keeps_config(env: _Env, capsys):
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3")
    rows_before = env.config_rows()
    _write_url_json(env.profile_dir / "cheacker_url.json", [{"url": "https://example.com/new"}])
    code, _out, _err = env.run(capsys, "import", "-p", PROFILE, "--yes")
    assert code == 0
    assert env.config_rows() == rows_before


def test_import_empty_url_file_clears_urls(env: _Env, capsys):
    env.run(capsys, "url", "add", "https://example.com/old", "-p", PROFILE)
    _write_url_json(env.profile_dir / "cheacker_url.json", [])
    assert env.run(capsys, "import", "-p", PROFILE, "--yes")[0] == 0
    assert env.store.list_urls(PROFILE) == []


def test_replace_profile_data_rolls_back_when_backup_fails(env: _Env, capsys):
    env.run(capsys, "url", "add", "https://example.com/old", "-p", PROFILE)
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=3")
    rows_before = env.config_rows()

    def failing_backup() -> None:
        raise sqlite3.OperationalError("disk full")

    with pytest.raises(sqlite3.OperationalError):
        env.store.replace_profile_data(
            PROFILE,
            url_records=[{"url": "https://example.com/new"}],
            config_sections={"scan": {"worker_threads": 9}},
            before_write=failing_backup,
        )
    assert [row["url"] for row in env.store.list_urls(PROFILE)] == ["https://example.com/old"]
    assert env.config_rows() == rows_before


def test_replace_profile_data_requires_something_to_replace(env: _Env):
    with pytest.raises(ValueError, match="required"):
        env.store.replace_profile_data(PROFILE)


def test_export_then_import_round_trip_restores_the_same_state(env: _Env, capsys, tmp_path: Path):
    env.run(capsys, "url", "add", "https://example.com/a", "-p", PROFILE)
    env.run(capsys, "url", "add", "https://example.com/b", "-p", PROFILE)
    env.run(capsys, "config", "set", "-p", PROFILE, "scan.worker_threads=6", "screenshot.enabled=true")
    store = env.store
    store.update_scan_results(PROFILE, [{"id": store.list_urls(PROFILE)[0]["id"], "result_vl": "keep-me"}])
    state_before = _state(env)

    out_dir = tmp_path / "rollback"
    assert env.run(capsys, "export", "-p", PROFILE, str(out_dir))[0] == 0
    # 前の版が使う想定: プロファイルのディレクトリへコピー（前の版は編集もする）
    for name in ("cheacker_url.json", "config.yaml"):
        (env.profile_dir / name).write_bytes((out_dir / name).read_bytes())
    edited = json.loads((env.profile_dir / "cheacker_url.json").read_text(encoding="utf-8"))
    edited.append({"url": "https://example.com/c"})
    _write_url_json(env.profile_dir / "cheacker_url.json", edited)

    assert env.run(capsys, "import", "-p", PROFILE, "--yes")[0] == 0
    state_after = _state(env)
    assert state_after["urls"] == [*state_before["urls"], ("https://example.com/c", "")]
    assert state_after["config"] == state_before["config"]
    # 書き出しが取り込める形（前の版のファイルを読み直せる）であること
    assert (env.profile_dir / "config.yaml.imported").is_file()


def _state(env: _Env) -> dict:
    store = env.store
    resolved = store.get_profile_config(PROFILE, env.base / "users" / "config.yaml")
    return {
        "urls": [(row["url"], row["result_vl"]) for row in store.list_urls(PROFILE)],
        # 節の有効な値（既定値で補う）。書き出し・取り込みのあとで、行の有無・出どころが変わっても、効く値は同じ
        "config": {name: {**default_section(name), **section.value} for name, section in resolved.sections.items()},
    }


# ----------------------------------------------------------------------
# 引数
# ----------------------------------------------------------------------


def test_missing_profile_option_is_an_argument_error(env: _Env):
    with pytest.raises(SystemExit) as excinfo:
        admin_cli.main(["--base-dir", str(env.base), "url", "list"])
    assert excinfo.value.code == 2


def test_no_command_is_an_argument_error():
    with pytest.raises(SystemExit) as excinfo:
        admin_cli.main([])
    assert excinfo.value.code == 2
