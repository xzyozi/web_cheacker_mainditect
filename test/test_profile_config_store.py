"""プロファイルの設定（一元定義ファイル・SQLiteStateStore の解決・保存・取り込み）のテスト（#117 D-3）。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import sqlite3
import threading

import pytest
import yaml

from storage import (
    ConfigFileUnreadableError,
    ConfigRevisionConflictError,
    ConfigSectionChange,
    ConfigValidationError,
    InvalidProfileError,
    SQLiteStateStore,
    app_config,
    read_config_file,
)
import storage.sqlite_store as sqlite_store

ROOT = Path(__file__).resolve().parent.parent
DS_PATH = ROOT / "docs" / "design" / "WCM-DS-001_データ構造仕様書.md"
TS_SCHEMA_PATH = ROOT / "web" / "apps" / "web-cheacker" / "src" / "schema" / "configSchema.ts"

DEFAULTS = {
    "scan": {"worker_threads": 2, "timeout_per_url": 60},
    "notification": {"type": "none", "notify_on_error": False},
    "screenshot": {"enabled": False, "email_width": 500, "permanent_width": 1920},
}


@pytest.fixture
def store(tmp_path):
    return SQLiteStateStore(tmp_path / "state.db")


@pytest.fixture
def common(tmp_path):
    path = tmp_path / "users" / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump({"scan": {"worker_threads": 5}, "notification": {"type": "email"}}),
        encoding="utf-8",
    )
    return path


def _write_profile_config(tmp_path: Path, content: str, profile: str = "jav") -> Path:
    path = tmp_path / "users" / profile / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _rows(db: Path) -> list[tuple]:
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(
            "SELECT profile, section, value_json, revision FROM profile_config ORDER BY profile, section"
        ).fetchall()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# 一元定義ファイル（config/config_schema.json）
# ----------------------------------------------------------------------


def test_schema_sections_and_defaults():
    assert app_config.allowed_sections() == ("scan", "notification", "screenshot")
    for section, expected in DEFAULTS.items():
        assert app_config.default_section(section) == expected
    # 廃止した項目は一元定義に含めない
    assert "temporary_dir" not in app_config.load_schema()["screenshot"]
    assert "permanent_dir" not in app_config.load_schema()["screenshot"]


def _parse_ds_default(cell: str):
    text = cell.strip()
    if text in ("真", "偽"):
        return text == "真"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    match = re.fullmatch(r"`([^`]+)`", text)
    if match:
        return match.group(1)
    return None  # 廃止した項目など、既定値を持たない行


def test_schema_defaults_match_the_data_structure_specification():
    """WCM-DS-001 §6 の既定値の表と一元定義ファイルが一致する（DS が正本）。"""
    text = DS_PATH.read_text(encoding="utf-8")
    ds_defaults: dict[str, object] = {}
    for match in re.finditer(r"^\|\s*`(\w+)\.(\w+)`\s*\|[^|]*\|([^|]*)\|", text, flags=re.MULTILINE):
        value = _parse_ds_default(match.group(3))
        if value is not None:
            ds_defaults[f"{match.group(1)}.{match.group(2)}"] = value
    schema_defaults = {
        f"{section}.{key}": spec.default
        for section, items in app_config.load_schema().items()
        for key, spec in items.items()
    }
    assert ds_defaults == schema_defaults


def _parse_ts_schema(text: str) -> dict[str, dict[str, dict[str, object]]]:
    """configSchema.ts から、節ごとの項目の型・範囲・選択肢を読む（ラベルと説明は読まない）。"""
    result: dict[str, dict[str, dict[str, object]]] = {}
    for block in re.split(r'\n\s*section:\s*"', text)[1:]:
        section = block.split('"', 1)[0]
        fields: dict[str, dict[str, object]] = {}
        for field_block in re.split(r'\n\s*key:\s*"', block)[1:]:
            key = field_block.split('"', 1)[0]
            info: dict[str, object] = {}
            type_match = re.search(r'\btype:\s*"(\w+)"', field_block)
            info["type"] = type_match.group(1) if type_match else None
            for bound in ("min", "max"):
                bound_match = re.search(rf"\b{bound}:\s*(-?\d+)", field_block)
                if bound_match:
                    info[bound] = int(bound_match.group(1))
            options = re.findall(r'\{\s*value:\s*"([^"]+)"', field_block)
            if options:
                info["choices"] = options
            fields[key] = info
        result[section] = fields
    return result


def test_schema_ranges_and_choices_match_the_web_config_schema():
    """画面の configSchema.ts と、範囲・選択肢が一致する（既定値は DS を正本として比べない）。"""
    parsed = _parse_ts_schema(TS_SCHEMA_PATH.read_text(encoding="utf-8"))
    schema = app_config.load_schema()
    assert set(parsed) == set(schema)
    type_map = {"number": ("integer", "number"), "boolean": ("boolean",), "select": ("string",)}
    for section, items in schema.items():
        assert set(parsed[section]) == set(items)
        for key, spec in items.items():
            ts = parsed[section][key]
            assert spec.type in type_map[str(ts["type"])], f"{section}.{key}"
            assert ts.get("min") == spec.min and ts.get("max") == spec.max, f"{section}.{key}"
            assert ts.get("choices") == (list(spec.choices) if spec.choices else None), f"{section}.{key}"


@pytest.mark.parametrize(
    ("section", "value", "fragment"),
    [
        ("scan", {"worker_threads": 0}, ">= 1"),
        ("scan", {"worker_threads": 17}, "<= 16"),
        ("scan", {"worker_threads": 2.5}, "integer"),
        ("scan", {"worker_threads": True}, "number"),
        ("scan", {"timeout_per_url": "60"}, "number"),
        ("scan", {"timeout_per_url": float("nan")}, "finite"),
        ("notification", {"type": "slack"}, "one of"),
        ("notification", {"notify_on_error": 1}, "boolean"),
        ("screenshot", {"email_width": 99}, ">= 100"),
        ("screenshot", {"temporary_dir": "x"}, "not an allowed item"),
        ("gmail", {"password": "x"}, "not an allowed section"),
        ("scan", [1], "object"),
    ],
)
def test_section_validation_rejects_bad_values(section, value, fragment):
    errors = app_config.section_errors(section, value)
    assert errors and fragment in errors[0]
    with pytest.raises(ConfigValidationError):
        app_config.validate_section(section, value)


def test_section_validation_accepts_partial_sections_and_floats():
    assert app_config.section_errors("scan", {}) == []
    assert app_config.section_errors("scan", {"timeout_per_url": 12.5}) == []
    assert app_config.section_errors("notification", {"type": "email", "notify_on_error": True}) == []


@pytest.mark.parametrize("name", ["jav", "a_b-1", "A" * 64])
def test_profile_name_validation_accepts(name):
    assert app_config.validate_profile_name(name) == name


@pytest.mark.parametrize("name", ["", "sample", "a/b", "..", "jav\n", "a" * 65, None, 1])
def test_profile_name_validation_rejects(name, store, tmp_path):
    assert not app_config.is_valid_profile_name(name)
    with pytest.raises(InvalidProfileError):
        app_config.validate_profile_name(name)
    if isinstance(name, str):
        with pytest.raises(InvalidProfileError):
            store.get_profile_config(name, tmp_path / "users" / "config.yaml")


# ----------------------------------------------------------------------
# 解決
# ----------------------------------------------------------------------


def test_resolution_without_rows_uses_common_then_default(store, common):
    resolved = store.get_profile_config("jav", common)

    assert resolved.config == {"scan": {"worker_threads": 5}, "notification": {"type": "email"}}
    assert resolved.section_states() == {
        "scan": {"source": "common", "revision": None},
        "notification": {"source": "common", "revision": None},
        "screenshot": {"source": "default", "revision": None},
    }
    assert resolved.source == "common"


def test_resolution_without_any_config_is_default(store, tmp_path):
    resolved = store.get_profile_config("jav", tmp_path / "missing.yaml")
    assert resolved.config == {}
    assert resolved.source == "default"


def test_resolution_prefers_profile_rows_section_by_section(store, common):
    saved = store.save_profile_config("jav", {"scan": ConfigSectionChange(None, {"worker_threads": 9})}, common)

    assert saved.config == {"scan": {"worker_threads": 9}, "notification": {"type": "email"}}
    assert saved.sections["scan"].source == "profile"
    assert saved.sections["notification"].source == "common"
    assert saved.source == "profile"
    # 別のプロファイルには影響しない
    assert store.get_profile_config("other", common).sections["scan"].source == "common"


def test_common_config_is_read_every_time(store, common):
    assert store.get_profile_config("jav", common).config["scan"] == {"worker_threads": 5}
    common.write_text(yaml.safe_dump({"scan": {"worker_threads": 7}}), encoding="utf-8")
    assert store.get_profile_config("jav", common).config == {"scan": {"worker_threads": 7}}


@pytest.mark.parametrize("content", ["scan: [\n", "- a\n", "scan: 1\n"])
def test_unreadable_common_config_is_treated_as_empty_with_a_warning(store, common, caplog, content):
    common.write_text(content, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="storage.sqlite_store"):
        resolved = store.get_profile_config("jav", common)
    assert resolved.config == {}
    assert any("common config" in r.message.lower() for r in caplog.records)


# ----------------------------------------------------------------------
# 保存（PATCH）
# ----------------------------------------------------------------------


def test_save_checks_revisions_and_assigns_new_ones(store, common, tmp_path):
    first = store.save_profile_config("jav", {"scan": ConfigSectionChange(None, {"worker_threads": 3})}, common)
    rev1 = first.sections["scan"].revision
    assert rev1 == 1

    # 行があるのに null を送る・古い版番号を送ると衝突し、何も書かない
    for stale in (None, rev1 + 100):
        with pytest.raises(ConfigRevisionConflictError) as excinfo:
            store.save_profile_config("jav", {"scan": ConfigSectionChange(stale, {"worker_threads": 4})}, common)
        conflict = excinfo.value.conflicts["scan"]
        assert (conflict.value, conflict.source, conflict.revision) == ({"worker_threads": 3}, "profile", rev1)

    second = store.save_profile_config("jav", {"scan": ConfigSectionChange(rev1, {"worker_threads": 4})}, common)
    assert second.sections["scan"].revision == 2
    assert second.config["scan"] == {"worker_threads": 4}
    assert [r[3] for r in _rows(tmp_path / "state.db")] == [2]


def test_save_is_atomic_across_sections(store, common, tmp_path):
    base = store.save_profile_config(
        "jav",
        {
            "scan": ConfigSectionChange(None, {"worker_threads": 3}),
            "screenshot": ConfigSectionChange(None, {"enabled": True}),
        },
        common,
    )
    before = _rows(tmp_path / "state.db")

    # 1つ（screenshot）の版番号が違えば、正しい版番号の scan も保存しない
    with pytest.raises(ConfigRevisionConflictError) as excinfo:
        store.save_profile_config(
            "jav",
            {
                "scan": ConfigSectionChange(base.sections["scan"].revision, {"worker_threads": 8}),
                "screenshot": ConfigSectionChange(999, {"enabled": False}),
            },
            common,
        )
    assert set(excinfo.value.conflicts) == {"screenshot"}
    assert _rows(tmp_path / "state.db") == before

    # 値の検査に1つでも落ちれば、何も保存しない
    with pytest.raises(ConfigValidationError):
        store.save_profile_config(
            "jav",
            {
                "scan": ConfigSectionChange(base.sections["scan"].revision, {"worker_threads": 8}),
                "notification": ConfigSectionChange(None, {"type": "slack"}),
            },
            common,
        )
    assert _rows(tmp_path / "state.db") == before


def test_save_null_returns_to_common_keeps_the_row_and_raises_revision(store, common, tmp_path):
    saved = store.save_profile_config("jav", {"scan": ConfigSectionChange(None, {"worker_threads": 3})}, common)
    rev = saved.sections["scan"].revision

    reset = store.save_profile_config("jav", {"scan": ConfigSectionChange(rev, None)}, common)

    assert reset.sections["scan"].source == "common"
    assert reset.config["scan"] == {"worker_threads": 5}
    assert reset.sections["scan"].revision is not None and reset.sections["scan"].revision > rev
    assert _rows(tmp_path / "state.db") == [("jav", "scan", None, reset.sections["scan"].revision)]
    # 行が無い節にも null を送れる（行を NULL で作る）
    created = store.save_profile_config("jav", {"screenshot": ConfigSectionChange(None, None)}, common)
    assert created.sections["screenshot"].source == "default"
    assert created.sections["screenshot"].revision is not None


def test_revisions_come_from_one_sequence_and_are_never_reused(store, common, tmp_path):
    seen: list[int] = []
    a = store.save_profile_config("jav", {"scan": ConfigSectionChange(None, {"worker_threads": 3})}, common)
    seen.append(a.sections["scan"].revision)
    b = store.save_profile_config("other", {"scan": ConfigSectionChange(None, {"worker_threads": 3})}, common)
    seen.append(b.sections["scan"].revision)
    c = store.save_profile_config(
        "jav",
        {
            "scan": ConfigSectionChange(a.sections["scan"].revision, None),
            "notification": ConfigSectionChange(None, {"type": "none"}),
        },
        common,
    )
    seen.extend([c.sections["scan"].revision, c.sections["notification"].revision])
    # 衝突した保存は番号を使わない（ROLLBACK される）
    with pytest.raises(ConfigRevisionConflictError):
        store.save_profile_config("jav", {"scan": ConfigSectionChange(1, {"worker_threads": 1})}, common)
    d = store.save_profile_config("jav", {"screenshot": ConfigSectionChange(None, {"enabled": True})}, common)
    seen.append(d.sections["screenshot"].revision)

    assert seen == [1, 2, 3, 4, 5]
    conn = sqlite3.connect(str(tmp_path / "state.db"))
    try:
        assert conn.execute("SELECT value FROM revision_sequence").fetchall() == [(5,)]
    finally:
        conn.close()


def test_save_rejects_bad_requests(store, common):
    with pytest.raises(ConfigValidationError):
        store.save_profile_config("jav", {}, common)
    with pytest.raises(ConfigValidationError):
        store.save_profile_config("jav", {"gmail": ConfigSectionChange(None, {"password": "x"})}, common)
    with pytest.raises(ConfigValidationError):
        store.save_profile_config("jav", {"scan": ConfigSectionChange("1", {})}, common)  # type: ignore[arg-type]


def test_concurrent_saves_with_the_same_revision_let_only_one_win(store, common):
    base = store.save_profile_config("jav", {"scan": ConfigSectionChange(None, {"worker_threads": 1})}, common)
    rev = base.sections["scan"].revision
    outcomes: list[str] = []
    barrier = threading.Barrier(4)

    def _save(n: int) -> None:
        barrier.wait()
        try:
            store.save_profile_config("jav", {"scan": ConfigSectionChange(rev, {"worker_threads": n})}, common)
            outcomes.append("ok")
        except ConfigRevisionConflictError:
            outcomes.append("conflict")

    threads = [threading.Thread(target=_save, args=(n,)) for n in range(2, 6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(outcomes) == ["conflict", "conflict", "conflict", "ok"]


# ----------------------------------------------------------------------
# 互換の PUT
# ----------------------------------------------------------------------


def test_replace_changed_sections_writes_only_sections_that_differ(store, common):
    resolved = store.replace_changed_sections(
        "jav",
        {
            "scan": {"worker_threads": 5},  # 共通の設定と同じ: 書かない
            "screenshot": {"enabled": True, "temporary_dir": "C:/tmp"},  # 古い画面が送る項目は取り除く
        },
        common,
    )
    assert resolved.sections["scan"].source == "common"
    assert resolved.sections["scan"].revision is None
    assert resolved.sections["screenshot"].source == "profile"
    assert resolved.config["screenshot"] == {"enabled": True}

    with pytest.raises(ConfigValidationError):
        store.replace_changed_sections("jav", {"gmail": {"password": "x"}}, common)
    with pytest.raises(ConfigValidationError):
        store.replace_changed_sections("jav", {"scan": {"worker_threads": 0}}, common)


# ----------------------------------------------------------------------
# 取り込み
# ----------------------------------------------------------------------


def test_import_creates_missing_sections_with_defaults_and_renames(store, common, tmp_path):
    path = _write_profile_config(tmp_path, yaml.safe_dump({"scan": {"worker_threads": 4}}))

    result = store.import_config_file_once("jav", path)

    assert result.status == "imported"
    assert result.from_file == ["scan"]
    assert result.defaulted == ["notification", "screenshot"]
    assert result.renamed_to == path.with_name("config.yaml.imported")
    assert not path.exists() and result.renamed_to.is_file()
    resolved = store.get_profile_config("jav", common)
    # 取り込んでも、効いている値（前の版はプロファイルのファイルだけを使う）を変えない。共通の email は使わない
    assert resolved.config == {
        "scan": {"worker_threads": 4},
        "notification": DEFAULTS["notification"],
        "screenshot": DEFAULTS["screenshot"],
    }
    assert {s.source for s in resolved.sections.values()} == {"profile"}
    assert sorted(s.revision for s in resolved.sections.values()) == [1, 2, 3]


@pytest.mark.parametrize("content", ["", "\n", "null\n", "# comment only\n"])
def test_import_of_an_empty_file_creates_all_sections_with_defaults(store, common, tmp_path, content):
    path = _write_profile_config(tmp_path, content)

    result = store.import_config_file_once("jav", path)

    assert result.status == "imported"
    assert result.defaulted == ["scan", "notification", "screenshot"]
    assert store.get_profile_config("jav", common).config == DEFAULTS


def test_import_keeps_sections_as_written_and_drops_unknown_parts_with_warnings(store, common, tmp_path, caplog):
    path = _write_profile_config(
        tmp_path,
        yaml.safe_dump(
            {
                "scan": {"worker_threads": 99, "unknown_item": 1},  # 範囲外は警告だけで取り込む
                "notification": None,  # null の節は項目のない節
                "screenshot": {"enabled": True, "temporary_dir": "C:/t", "permanent_dir": "C:/p"},
                "gmail": {"password": "x"},
            }
        ),
    )

    with caplog.at_level(logging.WARNING, logger="storage.sqlite_store"):
        result = store.import_config_file_once("jav", path)

    assert result.status == "imported"
    assert store.get_profile_config("jav", common).config == {
        "scan": {"worker_threads": 99},
        "notification": {},
        "screenshot": {"enabled": True},
    }
    joined = "\n".join(result.warnings)
    for fragment in ("gmail", "temporary_dir", "permanent_dir", "unknown_item", "scan.worker_threads"):
        assert fragment in joined
    assert sum("Config import for profile 'jav'" in r.message for r in caplog.records) == len(result.warnings)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("scan: [\n", "YAML"),
        ("- a\n- b\n", "最上位"),
        ("scan: 1\n", "節 scan"),
        ("notification: [a]\n", "節 notification"),
    ],
)
def test_import_refuses_unreadable_files_without_recording_or_renaming(store, common, tmp_path, content, reason):
    path = _write_profile_config(tmp_path, content)

    with pytest.raises(ConfigFileUnreadableError) as excinfo:
        store.import_config_file_once("jav", path)

    assert reason in excinfo.value.reason
    assert excinfo.value.exit_code == 81
    assert path.is_file()
    assert _rows(tmp_path / "state.db") == []
    # 直せば取り込める（記録が無いため）
    path.write_text(yaml.safe_dump({"scan": {"worker_threads": 3}}), encoding="utf-8")
    assert store.import_config_file_once("jav", path).status == "imported"


def test_import_refuses_files_with_a_bad_encoding(store, tmp_path):
    path = _write_profile_config(tmp_path, "")
    path.write_bytes(b"scan:\n  worker_threads: \xff\xfe\n")

    with pytest.raises(ConfigFileUnreadableError, match="UnicodeDecodeError"):
        store.import_config_file_once("jav", path)
    assert path.is_file()


def test_read_config_file_matches_the_import_rules(tmp_path):
    path = _write_profile_config(tmp_path, yaml.safe_dump({"scan": {"worker_threads": 3}, "other": {}}))
    sections, warnings = read_config_file(path)
    assert sections == {"scan": {"worker_threads": 3}}
    assert len(warnings) == 1 and "other" in warnings[0]


def test_import_without_a_file_records_nothing(store, common, tmp_path):
    path = tmp_path / "users" / "jav" / "config.yaml"
    assert store.import_config_file_once("jav", path).status == "no_file"
    assert _rows(tmp_path / "state.db") == []
    _write_profile_config(tmp_path, "")
    assert store.import_config_file_once("jav", path).status == "imported"


def test_import_happens_once_and_warns_about_a_leftover_file(store, common, tmp_path, caplog):
    path = _write_profile_config(tmp_path, yaml.safe_dump({"scan": {"worker_threads": 4}}))
    assert store.import_config_file_once("jav", path).status == "imported"
    before = _rows(tmp_path / "state.db")

    _write_profile_config(tmp_path, yaml.safe_dump({"scan": {"worker_threads": 8}}))
    with caplog.at_level(logging.WARNING, logger="storage.sqlite_store"):
        again = store.import_config_file_once("jav", path)

    assert again.status == "already_imported"
    assert _rows(tmp_path / "state.db") == before
    assert path.is_file()  # 読まず、名前も変えない
    assert any("already imported" in r.message for r in caplog.records)
    # 取り込み済みなら、読めないファイルでも読まない
    path.write_text("scan: [\n", encoding="utf-8")
    assert store.import_config_file_once("jav", path).status == "already_imported"


def test_import_keeps_rows_saved_before_the_file_appeared(store, common, tmp_path):
    saved = store.save_profile_config("jav", {"scan": ConfigSectionChange(None, {"worker_threads": 6})}, common)
    path = _write_profile_config(tmp_path, yaml.safe_dump({"scan": {"worker_threads": 4}}))

    result = store.import_config_file_once("jav", path)

    assert result.kept_existing == ["scan"]
    resolved = store.get_profile_config("jav", common)
    assert resolved.config["scan"] == {"worker_threads": 6}
    assert resolved.sections["scan"].revision == saved.sections["scan"].revision


def test_import_still_counts_when_renaming_fails(store, common, tmp_path, monkeypatch, caplog):
    path = _write_profile_config(tmp_path, yaml.safe_dump({"scan": {"worker_threads": 4}}))

    def _fail(src, dst):
        raise OSError("locked")

    monkeypatch.setattr(sqlite_store.os, "replace", _fail)
    with caplog.at_level(logging.WARNING, logger="storage.sqlite_store"):
        result = store.import_config_file_once("jav", path)
    monkeypatch.setattr(sqlite_store.os, "replace", os.replace)

    assert result.status == "imported" and result.renamed_to is None
    assert path.is_file()
    assert any("Could not rename" in r.message for r in caplog.records)
    assert store.import_config_file_once("jav", path).status == "already_imported"


def test_import_keeps_numbered_imported_files(store, tmp_path):
    path = _write_profile_config(tmp_path, "")
    path.with_name("config.yaml.imported").write_text("old", encoding="utf-8")

    result = store.import_config_file_once("jav", path)

    assert result.renamed_to == path.with_name("config.yaml.imported.1")


def test_import_records_once_for_concurrent_callers(tmp_path):
    db = tmp_path / "state.db"
    SQLiteStateStore(db)
    path = _write_profile_config(tmp_path, yaml.safe_dump({"scan": {"worker_threads": 4}}))
    statuses: list[str] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def _run() -> None:
        try:
            barrier.wait()
            statuses.append(SQLiteStateStore(db).import_config_file_once("jav", path).status)
        except Exception as exc:  # noqa: BLE001 - スレッド内の失敗を集めて主スレッドで検証する
            errors.append(exc)

    threads = [threading.Thread(target=_run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert statuses.count("imported") == 1
    assert len(_rows(db)) == 3
