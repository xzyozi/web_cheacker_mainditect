"""設定の一元定義（``config/config_schema.json``）を読み、節・値・プロファイル名を検査する（ADR-004 2.4）。

許可する節、各項目の型・既定値・範囲・選択肢は、WCM-DS-001 §6 を正本とし、実装では ``config/config_schema.json`` の
1つに置く。正本サーバー（``web_api.server``）とスキャンの CLI（``SQLiteStateStore`` 経由）は、このモジュールを通して
同じ検査を使う。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from functools import lru_cache
import json
import math
from pathlib import Path
import re
from typing import Any

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "config" / "config_schema.json"

_PROFILE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
RESERVED_PROFILES = frozenset({"sample"})

# 廃止した項目。取り込みでは捨てて警告し、互換の PUT では比べる前に取り除く（一元定義ファイルには載せない）
REMOVED_ITEMS: dict[str, tuple[str, ...]] = {"screenshot": ("temporary_dir", "permanent_dir")}

_TYPES = ("integer", "number", "string", "boolean")


class ConfigValidationError(ValueError):
    """設定の節・値が一元定義に合わない場合に送出される。``errors`` に項目ごとの理由を持つ。"""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


class InvalidProfileError(ValueError):
    """プロファイル名が ``[A-Za-z0-9_-]{1,64}`` でない、または予約名の場合に送出される。"""


@dataclass(frozen=True)
class ItemSpec:
    """1つの項目の型・既定値・範囲・選択肢。"""

    type: str
    default: Any
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] | None = None


def _parse_item(section: str, key: str, raw: Any) -> ItemSpec:
    if not isinstance(raw, dict) or raw.get("type") not in _TYPES or "default" not in raw:
        raise ValueError(f"config_schema.json: {section}.{key} の定義が不正です。")
    choices = raw.get("choices")
    return ItemSpec(
        type=raw["type"],
        default=raw["default"],
        min=raw.get("min"),
        max=raw.get("max"),
        choices=tuple(choices) if isinstance(choices, list) else None,
    )


@lru_cache(maxsize=1)
def load_schema() -> dict[str, dict[str, ItemSpec]]:
    """一元定義ファイルを読み、``{節: {項目: ItemSpec}}`` を返す。"""
    raw = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    sections = raw.get("sections") if isinstance(raw, dict) else None
    if not isinstance(sections, dict) or not sections:
        raise ValueError("config_schema.json: sections がありません。")
    schema: dict[str, dict[str, ItemSpec]] = {}
    for section, items in sections.items():
        if not isinstance(items, dict):
            raise ValueError(f"config_schema.json: 節 {section} の定義が不正です。")
        schema[section] = {key: _parse_item(section, key, spec) for key, spec in items.items()}
    for section, items in schema.items():
        for key, spec in items.items():
            errors = _check_item(section, key, spec, spec.default)
            if errors:
                raise ValueError(f"config_schema.json: 既定値が定義に合いません: {'; '.join(errors)}")
    return schema


def allowed_sections() -> tuple[str, ...]:
    """許可する節の一覧（一元定義ファイルの順）。"""
    return tuple(load_schema())


def default_section(section: str) -> dict[str, Any]:
    """節のすべての項目を、WCM-DS-001 の既定値で埋めた辞書を返す。"""
    return {key: copy.deepcopy(spec.default) for key, spec in load_schema()[section].items()}


def validate_profile_name(profile: Any) -> str:
    """プロファイル名を検査して返す。不正なら ``InvalidProfileError``。"""
    if not isinstance(profile, str) or not _PROFILE_RE.fullmatch(profile) or profile in RESERVED_PROFILES:
        raise InvalidProfileError(f"Invalid profile name: {profile!r}")
    return profile


def is_valid_profile_name(profile: Any) -> bool:
    try:
        validate_profile_name(profile)
    except InvalidProfileError:
        return False
    return True


def _check_item(section: str, key: str, spec: ItemSpec, value: Any) -> list[str]:
    name = f"{section}.{key}"
    if spec.type == "boolean":
        return [] if isinstance(value, bool) else [f"{name} must be a boolean."]
    if spec.type == "string":
        if not isinstance(value, str):
            return [f"{name} must be a string."]
        if spec.choices is not None and value not in spec.choices:
            return [f"{name} must be one of {list(spec.choices)}."]
        return []
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return [f"{name} must be a number."]
    if spec.type == "integer" and not isinstance(value, int):
        return [f"{name} must be an integer."]
    if not math.isfinite(value):
        return [f"{name} must be a finite number."]
    if spec.min is not None and value < spec.min:
        return [f"{name} must be >= {spec.min}."]
    if spec.max is not None and value > spec.max:
        return [f"{name} must be <= {spec.max}."]
    return []


def section_errors(section: str, value: Any) -> list[str]:
    """節の値を検査し、理由の一覧を返す（空なら合格）。項目の欠けは許し、知らない項目は誤りとする。"""
    schema = load_schema()
    if section not in schema:
        return [f"{section} is not an allowed section."]
    if not isinstance(value, dict):
        return [f"{section} must be an object."]
    errors: list[str] = []
    for key, item in value.items():
        spec = schema[section].get(key) if isinstance(key, str) else None
        if spec is None:
            errors.append(f"{section}.{key} is not an allowed item.")
            continue
        errors.extend(_check_item(section, key, spec, item))
    return errors


def validate_section(section: str, value: Any) -> dict[str, Any]:
    """節の値を検査して返す。不合格なら ``ConfigValidationError``。"""
    errors = section_errors(section, value)
    if errors:
        raise ConfigValidationError(errors)
    return dict(value)


def strip_removed_items(section: str, value: dict[str, Any]) -> dict[str, Any]:
    """廃止した項目を取り除いた写しを返す。"""
    removed = REMOVED_ITEMS.get(section, ())
    return {key: item for key, item in value.items() if key not in removed}


def clean_imported_section(section: str, value: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """取り込む節から、廃止した項目と知らない項目を捨てる。型・範囲・選択肢に合わない値は警告だけで残す。

    戻り値は ``(取り込む値, 警告の一覧)``。項目の欠けは補わない（効いている値を変えないため）。
    """
    items = load_schema()[section]
    removed = REMOVED_ITEMS.get(section, ())
    cleaned: dict[str, Any] = {}
    warnings: list[str] = []
    for key, item in value.items():
        if key in removed:
            warnings.append(f"{section}.{key} は廃止した項目のため、取り込みません。")
        elif not isinstance(key, str) or key not in items:
            warnings.append(f"{section}.{key} は知らない項目のため、取り込みません。")
        else:
            cleaned[key] = item
            warnings.extend(
                f"{msg}（範囲・選択肢に合いませんが、そのまま取り込みます）"
                for msg in _check_item(section, key, items[key], item)
            )
    return cleaned, warnings
