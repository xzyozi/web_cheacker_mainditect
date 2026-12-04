"""Web 更新チェッカー向け HTTP API サーバー（#104）。"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Awaitable, Callable

import aiohttp
from aiohttp import web

from storage import (
    ConfigFileUnreadableError,
    ConfigRevisionConflictError,
    ConfigSectionChange,
    ConfigValidationError,
    DuplicateUrlError,
    InvalidUrlError,
    ProfileConfig,
    ScanAlreadyRunningError,
    SchemaError,
    SQLiteStateStore,
    UrlFileUnreadableError,
)
from storage.app_config import allowed_sections, is_valid_profile_name
from storage.sqlite_store import validate_http_url
from web_api.auth import AuthConfig

logger = logging.getLogger(__name__)

_BASE_PATH_SEGMENT_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_HEAD_TAG_RE = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
_PUBLIC_ROUTES = {("GET", "/api/health"), ("POST", "/api/auth/login")}
# 許可する節の一覧は、正本サーバーと CLI が共有する一元定義（config/config_schema.json）から読む
_ALLOWED_CONFIG_SECTIONS = frozenset(allowed_sections())


class _BackgroundTasks:
    """実行中のバックグラウンドスキャンタスク群を追跡・クリーンアップする。"""

    def __init__(self) -> None:
        self.tasks: set[asyncio.Task[None]] = set()

    def track(self, task: asyncio.Task[None]) -> None:
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def cancel_all(self) -> None:
        pending = list(self.tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


class _LoginRateLimiter:
    """クライアント単位のログイン失敗回数と待機時間を管理する簡易レートリミッタ。"""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: float = 60.0,
        fail_delay_seconds: float = 0.5,
    ) -> None:
        self.max_attempts = max(1, max_attempts)
        self.window_seconds = max(1.0, window_seconds)
        self.fail_delay_seconds = max(0.0, fail_delay_seconds)
        self._failures: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._failures.get(key)
        if bucket is None:
            bucket = deque()
            self._failures[key] = bucket
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def check_retry_after(self, key: str, now: float | None = None) -> int | None:
        ts = time.monotonic() if now is None else now
        bucket = self._prune(key, ts)
        if len(bucket) < self.max_attempts:
            return None
        return max(1, math.ceil((bucket[0] + self.window_seconds) - ts))

    def record_failure(self, key: str, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        bucket = self._prune(key, ts)
        bucket.append(ts)

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


STORE_KEY: web.AppKey[SQLiteStateStore] = web.AppKey("sqlite_store", SQLiteStateStore)
AUTH_KEY: web.AppKey[AuthConfig] = web.AppKey("auth_config", AuthConfig)
BASE_DIR_KEY: web.AppKey[Path] = web.AppKey("base_dir", Path)
RUNNER_KEY: web.AppKey[Callable[[str, str], Awaitable[int]]] = web.AppKey("scan_runner")
TASKS_KEY: web.AppKey[_BackgroundTasks] = web.AppKey("background_tasks", _BackgroundTasks)
LOGIN_LIMITER_KEY: web.AppKey[_LoginRateLimiter] = web.AppKey("login_limiter", _LoginRateLimiter)
BASE_PATH_KEY: web.AppKey[str] = web.AppKey("base_path", str)
RELAY_UPSTREAM_KEY: web.AppKey[str] = web.AppKey("relay_upstream_url", str)
RELAY_CLIENT_SESSION_KEY: web.AppKey[aiohttp.ClientSession] = web.AppKey("relay_client_session", aiohttp.ClientSession)
AUTH_SUBJECT_KEY: web.RequestKey[str] = web.RequestKey("auth_subject", str)

_HOP_BY_HOP_REQUEST_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
        "accept-encoding",
    }
)
_HOP_BY_HOP_RESPONSE_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "content-encoding",
    }
)


def normalize_base_path(raw: str | None) -> str:
    """公開用ベースパスを正規化する（ルートは ''、サブパスは '/<segment>' 形式）。"""
    if raw is None:
        return ""
    trimmed = raw.strip()
    if not trimmed or trimmed == "/":
        return ""
    segments = trimmed.strip("/").split("/")
    if not all(_BASE_PATH_SEGMENT_RE.fullmatch(seg) for seg in segments):
        raise ValueError(f"Invalid base_path: {raw!r}")
    return "/" + "/".join(segments)


def _strip_base_path(base_path: str, path: str) -> str:
    if not base_path:
        return path
    if path == base_path:
        return "/"
    prefix = f"{base_path}/"
    if path.startswith(prefix):
        return path[len(base_path) :]
    # プレフィックス不一致時も元パスを返し、/api/* 等が認証ミドルウェアでフェイルクローズになるよう維持する
    return path


def _is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _is_relay_path(path: str) -> bool:
    return path == "/relay" or path.startswith("/relay/")


def _validate_profile_name(profile: str) -> str | None:
    # プロファイル名の検査は CLI と共有する（storage.app_config）
    return profile if is_valid_profile_name(profile) else None


def _resolve_profile_dir(base_dir: Path, profile: str) -> Path | None:
    valid = _validate_profile_name(profile)
    if valid is None:
        return None
    users_root = (base_dir / "users").resolve()
    candidate = (users_root / valid).resolve()
    if not candidate.is_relative_to(users_root) or not candidate.is_dir():
        return None
    return candidate


def _resolve_safe_child(parent_dir: Path, filename: str) -> Path | None:
    if not filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        return None
    base = parent_dir.resolve()
    target = (base / filename).resolve()
    if not target.is_relative_to(base):
        return None
    return target


# 正本サーバーの停止のとき、起動したスキャンの CLI が終わるのを待つ時間。過ぎたら強制的に終わらせる
RUNNER_TERMINATE_WAIT_SECONDS = 10.0


async def _default_subprocess_runner(base_dir: Path, profile: str, job_id: str, db_path: Path | None = None) -> int:
    """スキャンの CLI をプロセスとして起動し、終了コードを返す。

    登録したジョブの ID を環境変数 ``WCM_JOB_ID`` で渡す（CLI がそのジョブを引き継ぐ）。引数はプロファイル名だけ。
    取り消され（サーバーの停止）たら、CLI を ``terminate`` し、``RUNNER_TERMINATE_WAIT_SECONDS`` 待って、
    終わらなければ ``kill`` してから、取り消しを再送出する。Windows の ``terminate`` は強制終了で、CLI の
    ``finally`` は動かない。ジョブは、呼び出し元（``_execute_scan_job``）が条件付きで failed にする。
    """
    script_path = base_dir / "src" / "web-cheackerV3.py"
    # スキャンの CLI が、このサーバーと同じ DB を使い、登録したジョブを引き継ぐようにする
    env = {**os.environ, "WCM_JOB_ID": job_id}
    if db_path is not None:
        env["WCM_DB_PATH"] = str(db_path)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script_path),
        profile,
        cwd=str(base_dir),
        env=env,
    )
    try:
        return await proc.wait()
    except asyncio.CancelledError:
        await _stop_process(proc)
        raise


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    """プロセスを終わらせる。``terminate`` して待ち、終わらなければ ``kill`` する。"""
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=RUNNER_TERMINATE_WAIT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("Scan process did not stop after terminate; killing it.")
        try:
            proc.kill()
        except ProcessLookupError:
            return
        await proc.wait()


def _extract_bearer_token(request: web.Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        token = header[len("Bearer ") :].strip()
        return token or None
    return None


@web.middleware
async def _auth_middleware(request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]):
    rel_path = _strip_base_path(request.app.get(BASE_PATH_KEY, ""), request.path)
    is_relay = _is_relay_path(rel_path)
    if (request.method, rel_path) in _PUBLIC_ROUTES or (not _is_api_path(rel_path) and not is_relay):
        return await handler(request)
    if is_relay and request.method == "OPTIONS":
        return await handler(request)

    auth = request.app[AUTH_KEY]
    if not auth.is_configured:
        return web.json_response({"error": "unauthorized", "message": "Valid bearer token is required."}, status=401)

    token = _extract_bearer_token(request)
    if token is None and is_relay and request.method == "GET" and rel_path.endswith("/notifications"):
        query_token = request.query.get("token", "").strip()
        token = query_token or None

    subject = auth.verify_bearer_token(token or "")
    if subject is None:
        return web.json_response({"error": "unauthorized", "message": "Valid bearer token is required."}, status=401)
    request[AUTH_SUBJECT_KEY] = subject
    return await handler(request)


async def _handle_health(request: web.Request) -> web.Response:
    auth = request.app[AUTH_KEY]
    return web.json_response(
        {
            "status": "ok",
            "auth_configured": auth.is_configured,
            "relay_enabled": RELAY_UPSTREAM_KEY in request.app,
        }
    )


async def _handle_login(request: web.Request) -> web.Response:
    auth = request.app[AUTH_KEY]
    if not auth.login_enabled:
        return web.json_response({"error": "login_disabled", "message": "Password login is not enabled."}, status=400)

    limiter = request.app[LOGIN_LIMITER_KEY]
    client_key = request.remote or "unknown"
    retry_after = limiter.check_retry_after(client_key)
    if retry_after is not None:
        return web.json_response(
            {"error": "rate_limited", "message": "Too many failed login attempts."},
            status=429,
            headers={"Retry-After": str(retry_after)},
        )

    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "invalid_payload"}, status=400)

    password = body.get("password")
    if not isinstance(password, str) or not auth.verify_password(password):
        limiter.record_failure(client_key)
        if limiter.fail_delay_seconds > 0:
            await asyncio.sleep(limiter.fail_delay_seconds)
        return web.json_response({"error": "invalid_credentials"}, status=401)

    limiter.reset(client_key)
    token, expires_at = auth.issue_token("operator")
    return web.json_response({"token": token, "token_type": "Bearer", "expires_at": expires_at})


async def _handle_me(request: web.Request) -> web.Response:
    return web.json_response({"subject": request.get(AUTH_SUBJECT_KEY, "unknown")})


async def _handle_list_profiles(request: web.Request) -> web.Response:
    users_dir = request.app[BASE_DIR_KEY] / "users"
    profiles: list[str] = []
    if users_dir.is_dir():
        for entry in sorted(users_dir.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and _validate_profile_name(entry.name) is not None:
                profiles.append(entry.name)
    return web.json_response({"profiles": profiles})


def _import_legacy_url_file(store: SQLiteStateStore, profile: str, json_path: Path) -> None:
    """旧 cheacker_url.json を、プロファイルごとに一度だけ取り込む。読めなくても、一覧・追加・削除は警告にとどめる。"""
    try:
        store.import_url_file_once(profile, json_path)
    except UrlFileUnreadableError as e:
        logger.warning(str(e))


async def _handle_list_urls(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"

    def _load() -> list[dict[str, Any]]:
        _import_legacy_url_file(store, profile, json_path)
        return store.list_urls(profile)

    urls = await asyncio.to_thread(_load)
    return web.json_response({"profile": profile, "urls": urls})


async def _handle_add_url(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(body, dict) or not isinstance(body.get("url"), str):
        return web.json_response({"error": "invalid_payload", "message": "'url' string is required."}, status=400)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"

    def _add() -> dict[str, Any]:
        _import_legacy_url_file(store, profile, json_path)
        return store.add_url(profile, body["url"])

    try:
        created = await asyncio.to_thread(_add)
    except InvalidUrlError as e:
        return web.json_response({"error": "invalid_url", "message": str(e)}, status=400)
    except DuplicateUrlError as e:
        return web.json_response({"error": "duplicate_url", "message": str(e)}, status=409)

    return web.json_response({"profile": profile, "item": created}, status=201)


async def _handle_delete_url(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    target_url = request.query.get("url")
    if not target_url:
        return web.json_response({"error": "missing_url"}, status=400)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"

    def _delete() -> bool:
        _import_legacy_url_file(store, profile, json_path)
        return store.delete_url(profile, target_url)

    deleted = await asyncio.to_thread(_delete)
    if not deleted:
        return web.json_response({"error": "url_not_found"}, status=404)

    return web.json_response({"deleted": True, "url": target_url})


def _import_legacy_config_file(store: SQLiteStateStore, profile: str, profile_dir: Path) -> None:
    """プロファイルの config.yaml を、一度だけ取り込む。読めなくても、設定の取得・保存は警告にとどめる。"""
    try:
        store.import_config_file_once(profile, profile_dir / "config.yaml")
    except ConfigFileUnreadableError as e:
        logger.warning(str(e))


def _common_config_path(request: web.Request) -> Path:
    return request.app[BASE_DIR_KEY] / "users" / "config.yaml"


def _config_response(profile: str, resolved: ProfileConfig) -> dict[str, Any]:
    return {
        "profile": profile,
        "source": resolved.source,
        "config": resolved.config,
        "sections": resolved.section_states(),
    }


def _unsupported_sections_response(sections: Any) -> web.Response | None:
    unknown = sorted(str(name) for name in sections if name not in _ALLOWED_CONFIG_SECTIONS)
    if unknown:
        return web.json_response({"error": "unsupported_config_section", "sections": unknown}, status=400)
    return None


async def _handle_get_config(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    store = request.app[STORE_KEY]
    common_path = _common_config_path(request)

    def _load() -> ProfileConfig:
        _import_legacy_config_file(store, profile, profile_dir)
        return store.get_profile_config(profile, common_path)

    resolved = await asyncio.to_thread(_load)
    return web.json_response(_config_response(profile, resolved))


async def _handle_patch_config(request: web.Request) -> web.Response:
    """変えた節だけを、節ごとの版番号付きで保存する。版番号が1つでも違えば何も保存せず 409（ADR-004 2.4）。"""
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    sections = body.get("sections") if isinstance(body, dict) else None
    if not isinstance(sections, dict) or not sections:
        return web.json_response(
            {"error": "invalid_payload", "message": "'sections' must be a non-empty object."}, status=400
        )
    unsupported = _unsupported_sections_response(sections)
    if unsupported is not None:
        return unsupported

    changes: dict[str, ConfigSectionChange] = {}
    for name, entry in sections.items():
        if not isinstance(entry, dict) or "revision" not in entry or "value" not in entry:
            return web.json_response(
                {
                    "error": "invalid_section_payload",
                    "section": name,
                    "message": "'revision' and 'value' are required.",
                },
                status=400,
            )
        revision = entry["revision"]
        if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int)):
            return web.json_response({"error": "invalid_revision", "section": name}, status=400)
        value = entry["value"]
        if value is not None and not isinstance(value, dict):
            return web.json_response({"error": "invalid_section_type", "section": name}, status=400)
        changes[name] = ConfigSectionChange(revision, value)

    store = request.app[STORE_KEY]
    common_path = _common_config_path(request)

    def _save() -> ProfileConfig:
        _import_legacy_config_file(store, profile, profile_dir)
        return store.save_profile_config(profile, changes, common_path)

    try:
        resolved = await asyncio.to_thread(_save)
    except ConfigValidationError as e:
        return web.json_response({"error": "invalid_config_value", "details": e.errors}, status=400)
    except ConfigRevisionConflictError as e:
        return web.json_response(
            {
                "error": "revision_conflict",
                "profile": profile,
                "sections": {name: section.to_dict() for name, section in e.conflicts.items()},
            },
            status=409,
        )
    return web.json_response(_config_response(profile, resolved))


async def _handle_put_config(request: web.Request) -> web.Response:
    """非推奨（互換のため残す）。画面が PATCH に移る次の変更で削除する。

    送られた各節を今効いている値と比べ、違う節だけを版番号を確かめずに書く。古い画面が送る
    ``screenshot.temporary_dir`` などの廃止した項目は、比べる前に取り除く。
    """
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "invalid_payload"}, status=400)

    raw_config = body.get("config", body)
    if not isinstance(raw_config, dict):
        return web.json_response({"error": "invalid_config"}, status=400)

    unsupported = _unsupported_sections_response(raw_config)
    if unsupported is not None:
        return unsupported
    for sec, val in raw_config.items():
        if not isinstance(val, dict):
            return web.json_response({"error": "invalid_section_type", "section": sec}, status=400)

    store = request.app[STORE_KEY]
    common_path = _common_config_path(request)

    def _replace() -> ProfileConfig:
        _import_legacy_config_file(store, profile, profile_dir)
        return store.replace_changed_sections(profile, raw_config, common_path)

    try:
        resolved = await asyncio.to_thread(_replace)
    except ConfigValidationError as e:
        return web.json_response({"error": "invalid_config_value", "details": e.errors}, status=400)
    return web.json_response(_config_response(profile, resolved))


async def _handle_get_image(request: web.Request) -> web.StreamResponse:
    profile = request.match_info["profile"]
    filename = request.match_info["filename"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    images_dir = profile_dir / "data" / "images"
    target = _resolve_safe_child(images_dir, filename)
    if target is None:
        return web.json_response({"error": "invalid_filename"}, status=400)
    if not target.is_file():
        return web.json_response({"error": "image_not_found"}, status=404)
    return web.FileResponse(target)


def _sync_list_logs(log_dir: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    if log_dir.is_dir():
        candidates = [p for p in log_dir.iterdir() if p.is_file() and p.suffix == ".log"]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for p in candidates[:50]:
            stat = p.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            files.append({"name": p.name, "size": stat.st_size, "modified_at": mtime})
    return files


def _read_log_tail(target: Path, tail_count: int) -> tuple[list[str], int]:
    buf: deque[str] = deque(maxlen=tail_count)
    total_lines = 0
    with target.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            total_lines += 1
            buf.append(line.rstrip("\r\n"))
    return list(buf), total_lines


async def _handle_list_logs(request: web.Request) -> web.Response:
    log_dir = request.app[BASE_DIR_KEY] / "log"
    files = await asyncio.to_thread(_sync_list_logs, log_dir)
    return web.json_response({"logs": files})


async def _handle_get_log(request: web.Request) -> web.Response:
    filename = request.match_info["filename"]
    log_dir = request.app[BASE_DIR_KEY] / "log"
    target = _resolve_safe_child(log_dir, filename)
    if target is None or target.suffix != ".log":
        return web.json_response({"error": "invalid_filename"}, status=400)
    if not target.is_file():
        return web.json_response({"error": "log_not_found"}, status=404)

    tail_raw = request.query.get("tail", "200")
    try:
        tail_count = max(1, min(int(tail_raw), 2000))
    except ValueError:
        tail_count = 200

    lines, total_lines = await asyncio.to_thread(_read_log_tail, target, tail_count)
    return web.json_response({"name": target.name, "lines": lines, "total_lines": total_lines})


async def _execute_scan_job(
    app: web.Application,
    job_id: str,
    profile: str,
) -> None:
    """スキャンの CLI を起動して待ち、終わったあとにジョブが未終了のときだけ failed にする（ADR-004 2.6）。

    ジョブの持ち主はスキャンの CLI で、成功・失敗は CLI 自身が記録する（件数の集計もしない）。ここでは、CLI が
    自分で終えられなかった場合（強制終了・起動の失敗・サーバーの停止）だけを、条件付きの更新で片づける。
    すでに終わっているジョブ（CLI が終えた、取り消された、時間切れ）は上書きされない。
    """
    store = app[STORE_KEY]
    runner = app[RUNNER_KEY]

    async def _fail_if_unfinished(message: str, exit_code: int | None = None) -> None:
        await asyncio.to_thread(
            store.finish_job_if_running, job_id, "failed", exit_code=exit_code, error_message=message
        )

    try:
        exit_code = await runner(profile, job_id)
        if exit_code != 0:
            await _fail_if_unfinished(f"Scan process exited with code {exit_code}.", exit_code)
        else:
            await _fail_if_unfinished("Scan process exited without finishing the job.", exit_code)
    except asyncio.CancelledError:
        # サーバーの停止。runner が CLI を終わらせている。Windows では CLI の finally が動かないため、ここで片づける
        await _fail_if_unfinished("Scan job cancelled during server shutdown.")
        raise
    except Exception as e:  # noqa: BLE001 - バックグラウンドジョブ境界: 例外を記録しジョブ状態を failed へ確定する
        logger.exception(f"Unexpected failure running scan job {job_id} for profile '{profile}'")
        await _fail_if_unfinished(f"Unexpected error ({type(e).__name__}).")


async def _handle_start_scan(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"

    def _create_job() -> dict[str, Any]:
        # 読めない取り込み元ファイルがあるプロファイルは、直すまでスキャンしない（ジョブも作らない）
        store.import_url_file_once(profile, json_path)
        store.import_config_file_once(profile, profile_dir / "config.yaml")
        return store.try_create_running_job(profile, trigger_source="web")

    try:
        job = await asyncio.to_thread(_create_job)
    except UrlFileUnreadableError as e:
        # ファイルのパスは応答に含めない（内部パスを露出しない）
        message = f"取り込み元の cheacker_url.json を読めません（{e.reason}）。直すか、不要なら削除してください。"
        return web.json_response({"error": "url_file_unreadable", "message": message}, status=409)
    except ConfigFileUnreadableError as e:
        message = f"取り込み元の config.yaml を読めません（{e.reason}）。直すか、不要なら削除してください。"
        return web.json_response({"error": "config_file_unreadable", "message": message}, status=409)
    except ScanAlreadyRunningError as e:
        return web.json_response({"error": "scan_already_running", "job_id": e.job_id}, status=409)

    try:
        task = asyncio.create_task(_execute_scan_job(request.app, job["id"], profile))
        request.app[TASKS_KEY].track(task)
    except Exception as e:  # noqa: BLE001 - ジョブ登録後の初期化失敗時に running のまま残留させない
        logger.exception(f"Failed to start scan job {job['id']} for profile '{profile}'")
        await asyncio.to_thread(
            store.finish_job,
            job["id"],
            status="failed",
            error_message=f"Failed to start scan ({type(e).__name__}).",
        )
        return web.json_response({"error": "scan_start_failed", "job_id": job["id"]}, status=500)

    return web.json_response({"job": job}, status=202)


async def _handle_list_profile_scans(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    store = request.app[STORE_KEY]

    def _list() -> list[dict[str, Any]]:
        # 止まったジョブが running のまま画面に出ないよう、返す前に時間切れのジョブを failed にする
        store.fail_stale_jobs()
        return store.list_jobs(profile=profile)

    return web.json_response({"profile": profile, "jobs": await asyncio.to_thread(_list)})


async def _handle_get_scan(request: web.Request) -> web.Response:
    job_id = request.match_info["job_id"]
    store = request.app[STORE_KEY]

    def _get() -> dict[str, Any] | None:
        store.fail_stale_jobs()
        return store.get_job(job_id)

    job = await asyncio.to_thread(_get)
    if job is None:
        return web.json_response({"error": "job_not_found"}, status=404)
    return web.json_response({"job": job})


async def _handle_cancel_scan(request: web.Request) -> web.Response:
    """実行中のジョブを取り消す。DB の更新だけを行い、持ち主の CLI の終了は待たない。

    持ち主の CLI は、次の生きていることを示す時刻の更新で、ジョブを失ったことに気づいて終わる（終了コード 83）。
    """
    job_id = request.match_info["job_id"]
    store = request.app[STORE_KEY]

    def _cancel() -> tuple[bool, dict[str, Any] | None]:
        cancelled = store.cancel_job(job_id, "Scan job cancelled via the API.")
        return cancelled, store.get_job(job_id)

    cancelled, job = await asyncio.to_thread(_cancel)
    if cancelled:
        return web.json_response({"job": job})
    if job is None:
        return web.json_response({"error": "job_not_found"}, status=404)
    return web.json_response({"error": "job_not_cancellable"}, status=409)


async def _parse_json_dict(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as e:
        raise ValueError("Request body must be valid JSON.") from e
    if not isinstance(body, dict):
        raise ValueError("Request body must be a JSON object.")
    return body


async def _run_relay_store(
    request: web.Request,
    op: Callable[[SQLiteStateStore, dict[str, Any]], dict[str, Any]],
) -> web.Response:
    try:
        body = await _parse_json_dict(request)
        result = await asyncio.to_thread(op, request.app[STORE_KEY], body)
    except ValueError as e:
        return web.json_response({"error": "invalid_payload", "message": str(e)}, status=400)
    return web.json_response(result)


async def _handle_relay_create_room(request: web.Request) -> web.Response:
    def _op(store: SQLiteStateStore, body: dict[str, Any]) -> dict[str, Any]:
        store.relay_create_room(body.get("tenantId"), body.get("roomId", ""))
        return {"ok": True}

    return await _run_relay_store(request, _op)


async def _handle_relay_get_room(request: web.Request) -> web.Response:
    def _op(store: SQLiteStateStore, body: dict[str, Any]) -> dict[str, Any]:
        return {"room": store.relay_get_room(body.get("tenantId"), body.get("roomId", ""))}

    return await _run_relay_store(request, _op)


async def _handle_relay_get_control_response(request: web.Request) -> web.Response:
    def _op(store: SQLiteStateStore, body: dict[str, Any]) -> dict[str, Any]:
        room = body.get("room")
        if not isinstance(room, dict):
            raise ValueError("room must be an object.")
        seq = store.relay_get_control_response(
            room.get("tenantId"),
            room.get("roomId", ""),
            body.get("requestId", ""),
            body.get("now"),  # type: ignore[arg-type]
        )
        return {"controlSeq": seq}

    return await _run_relay_store(request, _op)


async def _handle_relay_commit_control(request: web.Request) -> web.Response:
    return await _run_relay_store(request, lambda store, body: store.relay_commit_control(body))


async def _handle_relay_append_events(request: web.Request) -> web.Response:
    return await _run_relay_store(request, lambda store, body: store.relay_append_events(body))


async def _handle_relay_expired_leases(request: web.Request) -> web.Response:
    def _op(store: SQLiteStateStore, body: dict[str, Any]) -> dict[str, Any]:
        return {"rooms": store.relay_list_expired_lease_rooms(body.get("now"))}  # type: ignore[arg-type]

    return await _run_relay_store(request, _op)


async def _handle_relay_next_lease_expiry(request: web.Request) -> web.Response:
    next_expiry = await asyncio.to_thread(request.app[STORE_KEY].relay_next_lease_expiry)
    return web.json_response({"nextExpiry": next_expiry})


async def _handle_relay_proxy(request: web.Request) -> web.StreamResponse:
    if RELAY_UPSTREAM_KEY not in request.app or RELAY_CLIENT_SESSION_KEY not in request.app:
        return web.json_response({"error": "relay_disabled"}, status=404)
    upstream_base = request.app[RELAY_UPSTREAM_KEY]
    session = request.app[RELAY_CLIENT_SESSION_KEY]

    raw_path = request.rel_url.raw_path
    relay_prefix = f"{request.app.get(BASE_PATH_KEY, '')}/relay"
    raw_suffix = raw_path[len(relay_prefix) :] if raw_path.startswith(relay_prefix) else ""
    target_url = f"{upstream_base}{raw_suffix}"
    if request.rel_url.raw_query_string:
        target_url = f"{target_url}?{request.rel_url.raw_query_string}"

    fwd_headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP_REQUEST_HEADERS}
    body = await request.read()

    try:
        async with session.request(
            request.method,
            target_url,
            headers=fwd_headers,
            data=body if body else None,
            allow_redirects=False,
        ) as upstream_res:
            resp_headers = {
                k: v for k, v in upstream_res.headers.items() if k.lower() not in _HOP_BY_HOP_RESPONSE_HEADERS
            }
            content_type = upstream_res.headers.get("Content-Type", "").lower()
            if "text/event-stream" in content_type:
                stream_resp = web.StreamResponse(
                    status=upstream_res.status,
                    reason=upstream_res.reason,
                    headers=resp_headers,
                )
                await stream_resp.prepare(request)
                try:
                    async for chunk in upstream_res.content.iter_any():
                        if chunk:
                            await stream_resp.write(chunk)
                    await stream_resp.write_eof()
                except ConnectionResetError:
                    return stream_resp
                return stream_resp

            resp_body = await upstream_res.read()
            return web.Response(
                status=upstream_res.status,
                reason=upstream_res.reason,
                headers=resp_headers,
                body=resp_body,
            )
    except aiohttp.ClientError as e:
        logger.warning(f"Relay upstream proxy error: {type(e).__name__}")
        return web.json_response(
            {"error": "relay_unavailable", "message": "Relay upstream server is unavailable."},
            status=502,
        )


async def _on_startup(app: web.Application) -> None:
    if RELAY_UPSTREAM_KEY in app:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=10.0, sock_read=None)
        app[RELAY_CLIENT_SESSION_KEY] = aiohttp.ClientSession(timeout=timeout)


async def _on_shutdown(app: web.Application) -> None:
    await app[TASKS_KEY].cancel_all()


async def _on_cleanup(app: web.Application) -> None:
    if RELAY_CLIENT_SESSION_KEY in app:
        session = app[RELAY_CLIENT_SESSION_KEY]
        if not session.closed:
            await session.close()


def _render_index_html_with_base_path(index_file: Path, base_path: str) -> str | None:
    raw_html = index_file.read_text(encoding="utf-8")
    if not _HEAD_TAG_RE.search(raw_html):
        return None
    href = f"{base_path}/" if base_path else "/"
    base_tags = f'<base href="{href}" /><meta name="wcm-base-path" content="{base_path}" />'
    return _HEAD_TAG_RE.sub(lambda match: f"{match.group(0)}\n  {base_tags}", raw_html, count=1)


def _make_static_handler(
    static_root: Path,
    base_path: str = "",
) -> Callable[[web.Request], Awaitable[web.StreamResponse]]:
    resolved_root = static_root.resolve()
    index_file = resolved_root / "index.html"
    index_headers = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}

    async def _handle_static(request: web.Request) -> web.StreamResponse:
        if base_path and request.path == base_path:
            raise web.HTTPFound(f"{base_path}/")

        rel_path = _strip_base_path(base_path, request.path)
        if _is_api_path(rel_path) or _is_relay_path(rel_path):
            return web.json_response({"error": "not_found"}, status=404)
        rel = rel_path.lstrip("/")
        if rel:
            candidate = (resolved_root / rel).resolve()
            if candidate.is_relative_to(resolved_root) and candidate.is_file():
                cache_control = "public, max-age=31536000, immutable" if rel.startswith("assets/") else "no-cache"
                return web.FileResponse(candidate, headers={"Cache-Control": cache_control})
            if rel.startswith("assets/"):
                return web.Response(status=404, text="Not Found")

        rendered_html = await asyncio.to_thread(_render_index_html_with_base_path, index_file, base_path)
        if rendered_html is not None:
            return web.Response(text=rendered_html, content_type="text/html", headers=index_headers)
        return web.FileResponse(index_file, headers=index_headers)

    return _handle_static


def create_app(
    base_dir: str | Path = ".",
    db_path: str | Path | None = None,
    auth_config: AuthConfig | None = None,
    scan_runner: Callable[[str, str], Awaitable[int]] | None = None,
    static_dir: str | Path | None = None,
    login_max_attempts: int = 5,
    login_fail_delay: float = 0.5,
    relay_upstream_url: str | None = None,
    base_path: str | None = None,
) -> web.Application:
    """Web API アプリケーションを構築する。認証未設定の場合は起動を拒否する（フェイルクローズ）。"""
    resolved_base = Path(base_dir).resolve()
    resolved_base_path = normalize_base_path(base_path if base_path is not None else os.environ.get("WCM_BASE_PATH"))
    resolved_auth = AuthConfig.from_env() if auth_config is None else auth_config
    if not resolved_auth.is_configured:
        raise ValueError(
            "Authentication must be configured (WCM_AUTH_TOKEN, WCM_AUTH_PASSWORD, or WCM_AUTH_PASSWORD_HASH)."
        )

    raw_relay_upstream = (
        relay_upstream_url if relay_upstream_url is not None else os.environ.get("WCM_RELAY_UPSTREAM_URL")
    )
    resolved_relay_upstream: str | None = None
    if raw_relay_upstream is not None and raw_relay_upstream.strip():
        resolved_relay_upstream = validate_http_url(raw_relay_upstream).rstrip("/")

    resolved_db = Path(db_path) if db_path is not None else resolved_base / "data" / "web_cheacker.db"
    # 起動時に未終了のジョブをまとめて failed にはしない。持ち主のスキャンの CLI が動いている場合があり、
    # 動いていないジョブは、生きていることを示す時刻の時間切れで failed にする（ADR-004 2.6）
    store = SQLiteStateStore(resolved_db)

    async def default_runner(profile: str, job_id: str) -> int:
        return await _default_subprocess_runner(resolved_base, profile, job_id, resolved_db)

    app = web.Application(middlewares=[_auth_middleware])
    app[BASE_DIR_KEY] = resolved_base
    app[BASE_PATH_KEY] = resolved_base_path
    app[STORE_KEY] = store
    app[AUTH_KEY] = resolved_auth
    app[RUNNER_KEY] = scan_runner if scan_runner is not None else default_runner
    app[TASKS_KEY] = _BackgroundTasks()
    app[LOGIN_LIMITER_KEY] = _LoginRateLimiter(
        max_attempts=login_max_attempts,
        fail_delay_seconds=login_fail_delay,
    )
    if resolved_relay_upstream is not None:
        app[RELAY_UPSTREAM_KEY] = resolved_relay_upstream

    app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    app.on_cleanup.append(_on_cleanup)

    p = resolved_base_path
    app.add_routes(
        [
            web.get(f"{p}/api/health", _handle_health),
            web.post(f"{p}/api/auth/login", _handle_login),
            web.get(f"{p}/api/auth/me", _handle_me),
            web.get(f"{p}/api/profiles", _handle_list_profiles),
            web.get(f"{p}/api/profiles/{{profile}}/urls", _handle_list_urls),
            web.post(f"{p}/api/profiles/{{profile}}/urls", _handle_add_url),
            web.delete(f"{p}/api/profiles/{{profile}}/urls", _handle_delete_url),
            web.get(f"{p}/api/profiles/{{profile}}/config", _handle_get_config),
            web.patch(f"{p}/api/profiles/{{profile}}/config", _handle_patch_config),
            # 非推奨: 画面が PATCH に移る次の変更で削除する
            web.put(f"{p}/api/profiles/{{profile}}/config", _handle_put_config),
            web.get(f"{p}/api/profiles/{{profile}}/images/{{filename}}", _handle_get_image),
            web.get(f"{p}/api/profiles/{{profile}}/scans", _handle_list_profile_scans),
            web.post(f"{p}/api/profiles/{{profile}}/scans", _handle_start_scan),
            web.get(f"{p}/api/scans/{{job_id}}", _handle_get_scan),
            web.post(f"{p}/api/scans/{{job_id}}/cancel", _handle_cancel_scan),
            web.get(f"{p}/api/logs", _handle_list_logs),
            web.get(f"{p}/api/logs/{{filename}}", _handle_get_log),
            web.post(f"{p}/api/relay-store/rooms/create", _handle_relay_create_room),
            web.post(f"{p}/api/relay-store/rooms/get", _handle_relay_get_room),
            web.post(f"{p}/api/relay-store/control-responses/get", _handle_relay_get_control_response),
            web.post(f"{p}/api/relay-store/control/commit", _handle_relay_commit_control),
            web.post(f"{p}/api/relay-store/events/append", _handle_relay_append_events),
            web.post(f"{p}/api/relay-store/leases/expired", _handle_relay_expired_leases),
            web.post(f"{p}/api/relay-store/leases/next-expiry", _handle_relay_next_lease_expiry),
        ]
    )

    if resolved_relay_upstream is not None:
        app.router.add_route("*", f"{p}/relay", _handle_relay_proxy)
        app.router.add_route("*", f"{p}/relay/{{tail:.*}}", _handle_relay_proxy)

    resolved_static = (Path(static_dir) if static_dir is not None else resolved_base / "web" / "dist").resolve()
    if resolved_static.is_dir() and (resolved_static / "index.html").is_file():
        static_handler = _make_static_handler(resolved_static, base_path=resolved_base_path)
        if resolved_base_path:
            app.router.add_get(resolved_base_path, static_handler)
            app.router.add_get(f"{resolved_base_path}/{{tail:.*}}", static_handler)
        else:
            app.router.add_get("/{tail:.*}", static_handler)

    return app


def main(argv: list[str] | None = None) -> None:
    """Web API サーバーの CLI エントリポイント。"""
    parser = argparse.ArgumentParser(description="Web Checker API server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Listen port (default: 8080)")
    parser.add_argument("--base-dir", default=".", help="Project base directory")
    parser.add_argument(
        "--base-path",
        default=None,
        help="Optional URL subpath prefix such as /web-checker (default: WCM_BASE_PATH or root /)",
    )
    parser.add_argument(
        "--relay-upstream-url",
        default=None,
        help="Upstream @wcm/relay-server base URL (default: WCM_RELAY_UPSTREAM_URL)",
    )
    args = parser.parse_args(argv)

    try:
        app = create_app(
            base_dir=args.base_dir,
            relay_upstream_url=args.relay_upstream_url,
            base_path=args.base_path,
        )
    except SchemaError as exc:
        # DB のスキーマの版が古い・互換でない場合は、移行のコマンドを案内して止まる（ADR-005）
        print(f"エラー: {exc}", file=sys.stderr)
        raise SystemExit(exc.exit_code) from exc
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
