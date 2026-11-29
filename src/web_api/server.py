"""Web 更新チェッカー向け HTTP API サーバー（#104）。"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import sys
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

from aiohttp import web
import yaml

from storage import DuplicateUrlError, InvalidUrlError, ScanAlreadyRunningError, SQLiteStateStore
from web_api.auth import AuthConfig

logger = logging.getLogger(__name__)

_PROFILE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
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


STORE_KEY: web.AppKey[SQLiteStateStore] = web.AppKey("sqlite_store", SQLiteStateStore)
AUTH_KEY: web.AppKey[AuthConfig] = web.AppKey("auth_config", AuthConfig)
BASE_DIR_KEY: web.AppKey[Path] = web.AppKey("base_dir", Path)
RUNNER_KEY: web.AppKey[Callable[[str], Awaitable[int]]] = web.AppKey("scan_runner")
TASKS_KEY: web.AppKey[_BackgroundTasks] = web.AppKey("background_tasks", _BackgroundTasks)
AUTH_SUBJECT_KEY: web.RequestKey[str] = web.RequestKey("auth_subject", str)


def _validate_profile_name(profile: str) -> str | None:
    if not _PROFILE_RE.match(profile) or profile in _RESERVED_PROFILES:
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
    if (request.method, request.path) in _PUBLIC_ROUTES or not request.path.startswith("/api/"):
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
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"error": "invalid_json"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "invalid_payload"}, status=400)

    password = body.get("password")
    if not isinstance(password, str) or not auth.verify_password(password):
        return web.json_response({"error": "invalid_credentials"}, status=401)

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
    store.import_urls_from_json_if_empty(profile, profile_dir / "cheacker_url.json")
    return web.json_response({"profile": profile, "urls": store.list_urls(profile)})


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
    store.import_urls_from_json_if_empty(profile, json_path)
    try:
        created = store.add_url(profile, body["url"])
    except InvalidUrlError as e:
        return web.json_response({"error": "invalid_url", "message": str(e)}, status=400)
    except DuplicateUrlError as e:
        return web.json_response({"error": "duplicate_url", "message": str(e)}, status=409)

    store.export_urls_to_json(profile, json_path)
    return web.json_response({"profile": profile, "item": created}, status=201)


async def _handle_delete_url(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    target_url = request.query.get("url")
    if target_url is None:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and isinstance(body.get("url"), str):
            target_url = body["url"]

    if not target_url:
        return web.json_response({"error": "missing_url"}, status=400)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"
    store.import_urls_from_json_if_empty(profile, json_path)
    deleted = store.delete_url(profile, target_url)
    if not deleted:
        return web.json_response({"error": "url_not_found"}, status=404)

    store.export_urls_to_json(profile, json_path)
    return web.json_response({"deleted": True, "url": target_url})


async def _handle_get_config(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    base_dir = request.app[BASE_DIR_KEY]
    profile_dir = _resolve_profile_dir(base_dir, profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    user_cfg_path = profile_dir / "config.yaml"
    common_cfg_path = base_dir / "users" / "config.yaml"

    source = "default"
    cfg_data: dict[str, Any] = {}
    for candidate_source, candidate_path in (("profile", user_cfg_path), ("common", common_cfg_path)):
        if candidate_path.is_file():
            try:
                loaded = yaml.safe_load(candidate_path.read_text(encoding="utf-8"))
                cfg_data = loaded if isinstance(loaded, dict) else {}
                source = candidate_source
                break
            except (yaml.YAMLError, OSError, UnicodeDecodeError) as e:
                return web.json_response({"error": "config_read_failed", "message": str(e)}, status=500)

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
    tmp_path = profile_dir / "config.yaml.tmp"
    yaml_text = yaml.safe_dump(raw_config, allow_unicode=True, sort_keys=False)
    tmp_path.write_text(yaml_text, encoding="utf-8")
    os.replace(tmp_path, target)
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


async def _handle_list_logs(request: web.Request) -> web.Response:
    log_dir = request.app[BASE_DIR_KEY] / "log"
    files: list[dict[str, Any]] = []
    if log_dir.is_dir():
        candidates = [p for p in log_dir.iterdir() if p.is_file() and p.suffix == ".log"]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for p in candidates[:50]:
            stat = p.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat().replace("+00:00", "Z")
            files.append({"name": p.name, "size": stat.st_size, "modified_at": mtime})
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

    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    return web.json_response({"name": target.name, "lines": lines[-tail_count:], "total_lines": len(lines)})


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
            synced = store.sync_urls_from_json(profile, json_path)
            store.finish_job(
                job_id,
                status="succeeded",
                exit_code=exit_code,
                summary={"url_count": len(synced)},
            )
        else:
            store.finish_job(
                job_id,
                status="failed",
                exit_code=exit_code,
                error_message=f"Scan process exited with code {exit_code}.",
            )
    except asyncio.CancelledError:
        store.finish_job(job_id, status="failed", error_message="Scan job cancelled during shutdown.")
        raise
    except Exception as e:  # noqa: BLE001 - バックグラウンドジョブ境界: 例外を記録しジョブ状態を failed へ確定する
        logger.exception(f"Unexpected failure running scan job {job_id} for profile '{profile}'")
        store.finish_job(job_id, status="failed", error_message=str(e))


async def _handle_start_scan(request: web.Request) -> web.Response:
    profile = request.match_info["profile"]
    profile_dir = _resolve_profile_dir(request.app[BASE_DIR_KEY], profile)
    if profile_dir is None:
        return web.json_response({"error": "profile_not_found"}, status=404)

    store = request.app[STORE_KEY]
    json_path = profile_dir / "cheacker_url.json"
    store.import_urls_from_json_if_empty(profile, json_path)

    try:
        job = store.try_create_running_job(profile, trigger_source="web")
    except ScanAlreadyRunningError as e:
        return web.json_response({"error": "scan_already_running", "job_id": e.job_id}, status=409)

    store.export_urls_to_json(profile, json_path)
    task = asyncio.create_task(_execute_scan_job(request.app, job["id"], profile, json_path))
    request.app[TASKS_KEY].track(task)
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
        if request.path.startswith("/api/"):
            return web.json_response({"error": "not_found"}, status=404)
        rel = request.path.lstrip("/")
        if rel:
            candidate = (resolved_root / rel).resolve()
            if candidate.is_relative_to(resolved_root) and candidate.is_file():
                return web.FileResponse(candidate)
        return web.FileResponse(index_file)

    return _handle_static


def create_app(
    base_dir: str | Path = ".",
    db_path: str | Path | None = None,
    auth_config: AuthConfig | None = None,
    allow_insecure_local: bool = False,
    scan_runner: Callable[[str], Awaitable[int]] | None = None,
    static_dir: str | Path | None = None,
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

    async def default_runner(profile: str) -> int:
        return await _default_subprocess_runner(resolved_base, profile)

    app = web.Application(middlewares=[_auth_middleware])
    app[BASE_DIR_KEY] = resolved_base
    app[STORE_KEY] = store
    app[AUTH_KEY] = resolved_auth
    app[RUNNER_KEY] = scan_runner if scan_runner is not None else default_runner
    app[TASKS_KEY] = _BackgroundTasks()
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
    parsed = urlparse(f"http://{host}")
    return host in ("127.0.0.1", "::1", "localhost") or parsed.hostname in ("127.0.0.1", "::1", "localhost")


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
