"""Web 更新チェッカー向け HTTP API サーバー（#104）。"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
from datetime import datetime, timezone
import ipaddress
import logging
import math
from pathlib import Path
import re
import sys
import time
from typing import Any, Awaitable, Callable

from aiohttp import web
import yaml

from storage import (
    DuplicateUrlError,
    InvalidUrlError,
    ScanAlreadyRunningError,
    SQLiteStateStore,
    atomic_write_text,
)
from web_api.auth import AuthConfig

logger = logging.getLogger(__name__)

_PROFILE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_RESERVED_PROFILES = {"sample"}
_PUBLIC_ROUTES = {("GET", "/api/health"), ("POST", "/api/auth/login")}
_ALLOWED_CONFIG_SECTIONS = {"scan", "notification", "screenshot"}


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
RUNNER_KEY: web.AppKey[Callable[[str], Awaitable[int]]] = web.AppKey("scan_runner")
TASKS_KEY: web.AppKey[_BackgroundTasks] = web.AppKey("background_tasks", _BackgroundTasks)
LOGIN_LIMITER_KEY: web.AppKey[_LoginRateLimiter] = web.AppKey("login_limiter", _LoginRateLimiter)
AUTH_SUBJECT_KEY: web.RequestKey[str] = web.RequestKey("auth_subject", str)


def _is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _validate_profile_name(profile: str) -> str | None:
    if not _PROFILE_RE.fullmatch(profile) or profile in _RESERVED_PROFILES:
        return None
    return profile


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


async def _default_subprocess_runner(base_dir: Path, profile: str) -> int:
    script_path = base_dir / "src" / "web-cheackerV3.py"
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script_path),
        profile,
        cwd=str(base_dir),
    )
    return await proc.wait()


def _extract_bearer_token(request: web.Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        token = header[len("Bearer ") :].strip()
        return token or None
    return None


@web.middleware
async def _auth_middleware(request: web.Request, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]):
    if (request.method, request.path) in _PUBLIC_ROUTES or not _is_api_path(request.path):
        return await handler(request)

    auth = request.app[AUTH_KEY]
    if not auth.is_configured:
        request[AUTH_SUBJECT_KEY] = "local-dev"
        return await handler(request)

    token = _extract_bearer_token(request)
    subject = auth.verify_bearer_token(token or "")
    if subject is None:
        return web.json_response({"error": "unauthorized", "message": "Valid bearer token is required."}, status=401)
    request[AUTH_SUBJECT_KEY] = subject
    return await handler(request)


async def _handle_health(request: web.Request) -> web.Response:
    auth = request.app[AUTH_KEY]
    return web.json_response({"status": "ok", "auth_configured": auth.is_configured})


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


async def _handle_list_urls(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"

    def _load() -> list[dict[str, Any]]:
        store.import_urls_from_json_if_empty(profile, json_path)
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
        store.import_urls_from_json_if_empty(profile, json_path)
        created_row = store.add_url(profile, body["url"])
        store.export_urls_to_json(profile, json_path)
        return created_row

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
        store.import_urls_from_json_if_empty(profile, json_path)
        deleted_ok = store.delete_url(profile, target_url)
        if deleted_ok:
            store.export_urls_to_json(profile, json_path)
        return deleted_ok

    deleted = await asyncio.to_thread(_delete)
    if not deleted:
        return web.json_response({"error": "url_not_found"}, status=404)

    return web.json_response({"deleted": True, "url": target_url})


def _sync_read_config(profile_dir: Path, base_dir: Path) -> tuple[str, dict[str, Any]]:
    user_cfg_path = profile_dir / "config.yaml"
    common_cfg_path = base_dir / "users" / "config.yaml"
    for candidate_source, candidate_path in (("profile", user_cfg_path), ("common", common_cfg_path)):
        if candidate_path.is_file():
            loaded = yaml.safe_load(candidate_path.read_text(encoding="utf-8"))
            cfg_data = loaded if isinstance(loaded, dict) else {}
            return candidate_source, cfg_data
    return "default", {}


async def _handle_get_config(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    base_dir = request.app[BASE_DIR_KEY]
    profile_dir = _resolve_profile_dir(base_dir, profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    try:
        source, cfg_data = await asyncio.to_thread(_sync_read_config, profile_dir, base_dir)
    except (yaml.YAMLError, OSError, UnicodeDecodeError):
        logger.exception(f"Failed to read config for profile '{profile}'")
        return web.json_response(
            {"error": "config_read_failed", "message": "Failed to read configuration file."}, status=500
        )

    return web.json_response({"profile": profile, "source": source, "config": cfg_data})


async def _handle_put_config(request: web.Request) -> web.Response:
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

    unknown_sections = set(raw_config.keys()) - _ALLOWED_CONFIG_SECTIONS
    if unknown_sections:
        return web.json_response(
            {"error": "unsupported_config_section", "sections": sorted(unknown_sections)},
            status=400,
        )
    for sec, val in raw_config.items():
        if not isinstance(val, dict):
            return web.json_response({"error": "invalid_section_type", "section": sec}, status=400)

    target = profile_dir / "config.yaml"
    yaml_text = yaml.safe_dump(raw_config, allow_unicode=True, sort_keys=False)
    await asyncio.to_thread(atomic_write_text, target, yaml_text)
    return web.json_response({"profile": profile, "source": "profile", "config": raw_config})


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
    json_path: Path,
) -> None:
    store = app[STORE_KEY]
    runner = app[RUNNER_KEY]
    try:
        exit_code = await runner(profile)
        if exit_code == 0:
            synced = await asyncio.to_thread(store.sync_urls_from_json, profile, json_path)
            await asyncio.to_thread(
                store.finish_job,
                job_id,
                status="succeeded",
                exit_code=exit_code,
                summary={"url_count": len(synced)},
            )
        else:
            await asyncio.to_thread(
                store.finish_job,
                job_id,
                status="failed",
                exit_code=exit_code,
                error_message=f"Scan process exited with code {exit_code}.",
            )
    except asyncio.CancelledError:
        await asyncio.to_thread(
            store.finish_job, job_id, status="failed", error_message="Scan job cancelled during shutdown."
        )
        raise
    except Exception as e:  # noqa: BLE001 - バックグラウンドジョブ境界: 例外を記録しジョブ状態を failed へ確定する
        logger.exception(f"Unexpected failure running scan job {job_id} for profile '{profile}'")
        await asyncio.to_thread(
            store.finish_job, job_id, status="failed", error_message=f"Unexpected error ({type(e).__name__})."
        )


async def _handle_start_scan(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"

    def _create_job() -> dict[str, Any]:
        store.import_urls_from_json_if_empty(profile, json_path)
        return store.try_create_running_job(profile, trigger_source="web")

    try:
        job = await asyncio.to_thread(_create_job)
    except ScanAlreadyRunningError as e:
        return web.json_response({"error": "scan_already_running", "job_id": e.job_id}, status=409)

    try:
        await asyncio.to_thread(store.export_urls_to_json, profile, json_path)
        task = asyncio.create_task(_execute_scan_job(request.app, job["id"], profile, json_path))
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
    return web.json_response({"profile": profile, "jobs": store.list_jobs(profile=profile)})


async def _handle_get_scan(request: web.Request) -> web.Response:
    job_id = request.match_info["job_id"]
    job = request.app[STORE_KEY].get_job(job_id)
    if job is None:
        return web.json_response({"error": "job_not_found"}, status=404)
    return web.json_response({"job": job})


async def _on_shutdown(app: web.Application) -> None:
    await app[TASKS_KEY].cancel_all()


def _make_static_handler(static_root: Path) -> Callable[[web.Request], Awaitable[web.StreamResponse]]:
    resolved_root = static_root.resolve()
    index_file = resolved_root / "index.html"

    async def _handle_static(request: web.Request) -> web.StreamResponse:
        if _is_api_path(request.path):
            return web.json_response({"error": "not_found"}, status=404)
        rel = request.path.lstrip("/")
        if rel:
            candidate = (resolved_root / rel).resolve()
            if candidate.is_relative_to(resolved_root) and candidate.is_file():
                cache_control = "public, max-age=31536000, immutable" if rel.startswith("assets/") else "no-cache"
                return web.FileResponse(candidate, headers={"Cache-Control": cache_control})
            if rel.startswith("assets/"):
                return web.Response(status=404, text="Not Found")
        return web.FileResponse(
            index_file,
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    return _handle_static


def create_app(
    base_dir: str | Path = ".",
    db_path: str | Path | None = None,
    auth_config: AuthConfig | None = None,
    allow_insecure_local: bool = False,
    scan_runner: Callable[[str], Awaitable[int]] | None = None,
    static_dir: str | Path | None = None,
    login_max_attempts: int = 5,
    login_fail_delay: float = 0.5,
) -> web.Application:
    """Web API アプリケーションを構築する。認証未設定かつ allow_insecure_local=False の場合は失敗する。"""
    resolved_base = Path(base_dir).resolve()
    resolved_auth = AuthConfig.from_env() if auth_config is None else auth_config
    if not resolved_auth.is_configured and not allow_insecure_local:
        raise ValueError(
            "Authentication must be configured (WCM_AUTH_TOKEN, WCM_AUTH_PASSWORD, or WCM_AUTH_PASSWORD_HASH)."
        )

    resolved_db = Path(db_path) if db_path is not None else resolved_base / "data" / "web_cheacker.db"
    store = SQLiteStateStore(resolved_db)
    recovered = store.fail_interrupted_jobs()
    if recovered:
        logger.warning(f"Recovered {recovered} interrupted scan job(s) to failed state on startup.")

    async def default_runner(profile: str) -> int:
        return await _default_subprocess_runner(resolved_base, profile)

    app = web.Application(middlewares=[_auth_middleware])
    app[BASE_DIR_KEY] = resolved_base
    app[STORE_KEY] = store
    app[AUTH_KEY] = resolved_auth
    app[RUNNER_KEY] = scan_runner if scan_runner is not None else default_runner
    app[TASKS_KEY] = _BackgroundTasks()
    app[LOGIN_LIMITER_KEY] = _LoginRateLimiter(
        max_attempts=login_max_attempts,
        fail_delay_seconds=login_fail_delay,
    )
    app.on_shutdown.append(_on_shutdown)

    app.add_routes(
        [
            web.get("/api/health", _handle_health),
            web.post("/api/auth/login", _handle_login),
            web.get("/api/auth/me", _handle_me),
            web.get("/api/profiles", _handle_list_profiles),
            web.get("/api/profiles/{profile}/urls", _handle_list_urls),
            web.post("/api/profiles/{profile}/urls", _handle_add_url),
            web.delete("/api/profiles/{profile}/urls", _handle_delete_url),
            web.get("/api/profiles/{profile}/config", _handle_get_config),
            web.put("/api/profiles/{profile}/config", _handle_put_config),
            web.get("/api/profiles/{profile}/images/{filename}", _handle_get_image),
            web.get("/api/profiles/{profile}/scans", _handle_list_profile_scans),
            web.post("/api/profiles/{profile}/scans", _handle_start_scan),
            web.get("/api/scans/{job_id}", _handle_get_scan),
            web.get("/api/logs", _handle_list_logs),
            web.get("/api/logs/{filename}", _handle_get_log),
        ]
    )

    resolved_static = (Path(static_dir) if static_dir is not None else resolved_base / "web" / "dist").resolve()
    if resolved_static.is_dir() and (resolved_static / "index.html").is_file():
        static_handler = _make_static_handler(resolved_static)
        app.router.add_get("/{tail:.*}", static_handler)

    return app


def _is_loopback_host(host: str) -> bool:
    cleaned = host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> None:
    """Web API サーバーの CLI エントリポイント。"""
    parser = argparse.ArgumentParser(description="Web Checker API server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Listen port (default: 8080)")
    parser.add_argument("--base-dir", default=".", help="Project base directory")
    parser.add_argument(
        "--allow-insecure-local",
        action="store_true",
        help="Allow running without auth ONLY when bound to loopback host",
    )
    args = parser.parse_args(argv)

    if args.allow_insecure_local and not _is_loopback_host(args.host):
        parser.error("--allow-insecure-local requires a loopback --host (127.0.0.1, ::1, or localhost).")

    app = create_app(base_dir=args.base_dir, allow_insecure_local=args.allow_insecure_local)
    web.run_app(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
