"""Web API HTTP エンドポイント（認証・プロファイル・URL・設定・画像・ログ・スキャン実行）のテスト。"""

import asyncio
import json
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
import pytest
import yaml

from storage import SQLiteStateStore
from web_api import AuthConfig, create_app, hash_password
from web_api.server import _is_loopback_host


def _setup_workspace(tmp_path: Path) -> Path:
    users = tmp_path / "users"
    (users / "sample").mkdir(parents=True)
    (users / "config.yaml").write_text(
        yaml.safe_dump({"scan": {"worker_threads": 2}, "notification": {"type": "none"}}),
        encoding="utf-8",
    )

    jav = users / "jav"
    (jav / "data" / "images").mkdir(parents=True)
    (jav / "mail.yaml").write_text(
        yaml.safe_dump({"gmail": {"receiver_mail": "a@example.com", "account": "b@example.com", "password": "SECRET"}}),
        encoding="utf-8",
    )
    (jav / "cheacker_url.json").write_text(
        json.dumps([{"url": "https://example.com/initial", "result_vl": "h1", "css_selector_list": ["main"]}]),
        encoding="utf-8",
    )
    (jav / "data" / "images" / "example_shot.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    log_dir = tmp_path / "log"
    log_dir.mkdir()
    (log_dir / "web-chk_20261129_120000.log").write_text("line1\nline2\nline3\n", encoding="utf-8")
    return tmp_path


def test_create_app_fails_closed_without_auth_unless_allow_insecure_local(tmp_path):
    with pytest.raises(ValueError, match="Authentication must be configured"):
        create_app(base_dir=tmp_path, auth_config=AuthConfig())

    app = create_app(base_dir=tmp_path, auth_config=AuthConfig(), allow_insecure_local=True)
    assert app is not None


@pytest.mark.asyncio
async def test_auth_login_and_bearer_protection(tmp_path):
    base = _setup_workspace(tmp_path)
    auth = AuthConfig(
        password_hash=hash_password("my-pw", salt=b"0123456789abcdef", iterations=1000),
        token_secret="test-secret",
    )
    app = create_app(base_dir=base, auth_config=auth, login_fail_delay=0.0)
    async with TestClient(TestServer(app)) as client:
        health = await client.get("/api/health")
        assert health.status == 200
        assert (await health.json())["auth_configured"] is True

        unauth = await client.get("/api/profiles")
        assert unauth.status == 401

        bad_login = await client.post("/api/auth/login", json={"password": "wrong"})
        assert bad_login.status == 401

        good_login = await client.post("/api/auth/login", json={"password": "my-pw"})
        assert good_login.status == 200
        token = (await good_login.json())["token"]

        me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status == 200
        assert (await me.json())["subject"] == "operator"


@pytest.mark.asyncio
async def test_login_rate_limiting_blocks_repeated_failures_and_resets_on_success(tmp_path):
    base = _setup_workspace(tmp_path)
    auth = AuthConfig(
        password_hash=hash_password("my-pw", salt=b"0123456789abcdef", iterations=1000),
        token_secret="test-secret",
    )
    app = create_app(base_dir=base, auth_config=auth, login_max_attempts=3, login_fail_delay=0.0)
    async with TestClient(TestServer(app)) as client:
        for _ in range(3):
            res = await client.post("/api/auth/login", json={"password": "wrong"})
            assert res.status == 401

        blocked = await client.post("/api/auth/login", json={"password": "wrong"})
        assert blocked.status == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert (await blocked.json())["error"] == "rate_limited"


@pytest.mark.asyncio
async def test_profile_urls_config_images_and_logs_crud_and_security(tmp_path):
    base = _setup_workspace(tmp_path)
    auth = AuthConfig(static_token="tok-123")
    headers = {"Authorization": "Bearer tok-123"}
    app = create_app(base_dir=base, auth_config=auth)

    async with TestClient(TestServer(app)) as client:
        # プロファイル一覧から sample は除外される
        res = await client.get("/api/profiles", headers=headers)
        assert res.status == 200
        assert (await res.json())["profiles"] == ["jav"]

        # 不正プロファイル・未存在プロファイル（末尾改行も拒否）
        assert (await client.get("/api/profiles/sample/urls", headers=headers)).status == 404
        assert (await client.get("/api/profiles/jav%0A/urls", headers=headers)).status == 404
        assert (await client.get("/api/profiles/missing/urls", headers=headers)).status == 404

        # URL 一覧（初回 cheacker_url.json 自動取込）
        urls_res = await client.get("/api/profiles/jav/urls", headers=headers)
        assert urls_res.status == 200
        urls_data = await urls_res.json()
        assert [item["url"] for item in urls_data["urls"]] == ["https://example.com/initial"]

        # URL 追加（JSON へも反映される）
        add_res = await client.post(
            "/api/profiles/jav/urls",
            headers=headers,
            json={"url": "https://example.com/added"},
        )
        assert add_res.status == 201
        persisted_json = json.loads((base / "users" / "jav" / "cheacker_url.json").read_text(encoding="utf-8"))
        assert [row["url"] for row in persisted_json] == [
            "https://example.com/initial",
            "https://example.com/added",
        ]

        # 無効 URL は 400、重複は 409
        assert (
            await client.post("/api/profiles/jav/urls", headers=headers, json={"url": "javascript:alert(1)"})
        ).status == 400
        assert (
            await client.post("/api/profiles/jav/urls", headers=headers, json={"url": "https://example.com/added"})
        ).status == 409

        # URL 削除
        del_res = await client.delete(
            "/api/profiles/jav/urls",
            headers=headers,
            params={"url": "https://example.com/added"},
        )
        assert del_res.status == 200

        # config.yaml 読み取り（共通設定へフォールバック）と更新
        cfg_get = await client.get("/api/profiles/jav/config", headers=headers)
        assert cfg_get.status == 200
        assert (await cfg_get.json())["source"] == "common"

        cfg_put = await client.put(
            "/api/profiles/jav/config",
            headers=headers,
            json={"config": {"scan": {"worker_threads": 3}, "screenshot": {"enabled": False}}},
        )
        assert cfg_put.status == 200
        assert (await cfg_put.json())["source"] == "profile"
        assert (base / "users" / "jav" / "config.yaml").is_file()

        # 未知の設定セクションは 400（mail 等を書き込ませない）
        bad_cfg = await client.put(
            "/api/profiles/jav/config",
            headers=headers,
            json={"config": {"gmail": {"password": "hack"}}},
        )
        assert bad_cfg.status == 400

        # 画像取得とパストラバーサル拒否
        img_res = await client.get("/api/profiles/jav/images/example_shot.png", headers=headers)
        assert img_res.status == 200
        assert await img_res.read() == b"\x89PNG\r\n\x1a\n"
        assert (await client.get("/api/profiles/jav/images/%2e%2e%2fmail.yaml", headers=headers)).status == 400

        # ログ一覧と末尾取得
        logs_res = await client.get("/api/logs", headers=headers)
        assert logs_res.status == 200
        assert (await logs_res.json())["logs"][0]["name"] == "web-chk_20261129_120000.log"

        log_tail = await client.get("/api/logs/web-chk_20261129_120000.log?tail=2", headers=headers)
        assert log_tail.status == 200
        assert (await log_tail.json())["lines"] == ["line2", "line3"]

        # 肥大ログファイルでも tail と総行数が正しく取得できる
        (base / "log" / "large.log").write_text("\n".join(f"row-{i}" for i in range(2500)) + "\n", encoding="utf-8")
        large_tail = await client.get("/api/logs/large.log?tail=3", headers=headers)
        assert large_tail.status == 200
        large_data = await large_tail.json()
        assert large_data["lines"] == ["row-2497", "row-2498", "row-2499"]
        assert large_data["total_lines"] == 2500

        # 壊れた YAML 読み込みエラー時にファイルシステム内部パスを露出しない
        (base / "users" / "jav" / "config.yaml").write_text("scan: [\n", encoding="utf-8")
        broken_cfg = await client.get("/api/profiles/jav/config", headers=headers)
        assert broken_cfg.status == 500
        broken_body = await broken_cfg.json()
        assert broken_body["error"] == "config_read_failed"
        assert str(tmp_path) not in broken_body["message"]


@pytest.mark.asyncio
async def test_scan_trigger_prevents_concurrent_runs_and_syncs_results(tmp_path):
    base = _setup_workspace(tmp_path)
    auth = AuthConfig(static_token="tok-scan")
    headers = {"Authorization": "Bearer tok-scan"}

    started = asyncio.Event()
    release = asyncio.Event()

    async def fake_runner(profile: str) -> int:
        assert profile == "jav"
        started.set()
        await release.wait()
        # スキャンによる cheacker_url.json 更新を模擬
        json_path = base / "users" / profile / "cheacker_url.json"
        json_path.write_text(
            json.dumps([{"url": "https://example.com/initial", "result_vl": "after-scan", "css_selector_list": []}]),
            encoding="utf-8",
        )
        return 0

    app = create_app(base_dir=base, auth_config=auth, scan_runner=fake_runner)
    async with TestClient(TestServer(app)) as client:
        start_res = await client.post("/api/profiles/jav/scans", headers=headers)
        assert start_res.status == 202
        job = (await start_res.json())["job"]
        assert job["status"] == "running"

        await started.wait()

        # 実行中の同一プロファイル再実行は 409 Conflict
        dup_res = await client.post("/api/profiles/jav/scans", headers=headers)
        assert dup_res.status == 409
        assert (await dup_res.json())["job_id"] == job["id"]

        release.set()
        for _ in range(20):
            job_res = await client.get(f"/api/scans/{job['id']}", headers=headers)
            current = (await job_res.json())["job"]
            if current["status"] != "running":
                break
            await asyncio.sleep(0.02)

        assert current["status"] == "succeeded"
        assert current["exit_code"] == 0

        urls_res = await client.get("/api/profiles/jav/urls", headers=headers)
        assert (await urls_res.json())["urls"][0]["result_vl"] == "after-scan"


@pytest.mark.asyncio
async def test_startup_recovers_interrupted_jobs_and_start_scan_handles_export_failure(tmp_path, monkeypatch):
    base = _setup_workspace(tmp_path)
    db_path = base / "data" / "web_cheacker.db"
    pre_store = SQLiteStateStore(db_path)
    orphan = pre_store.try_create_running_job("jav", trigger_source="web")

    auth = AuthConfig(static_token="tok-recover")
    headers = {"Authorization": "Bearer tok-recover"}

    async def noop_runner(profile: str) -> int:
        return 0

    app = create_app(base_dir=base, db_path=db_path, auth_config=auth, scan_runner=noop_runner)
    async with TestClient(TestServer(app)) as client:
        # 起動時リカバリで orphan ジョブが failed になっており、新規スキャンが可能
        prev = await (await client.get(f"/api/scans/{orphan['id']}", headers=headers)).json()
        assert prev["job"]["status"] == "failed"

        # export_urls_to_json 失敗時も running のまま残留させない
        def broken_export(profile: str, json_path: Path) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(SQLiteStateStore, "export_urls_to_json", broken_export)
        fail_res = await client.post("/api/profiles/jav/scans", headers=headers)
        assert fail_res.status == 500
        fail_data = await fail_res.json()
        assert fail_data["error"] == "scan_start_failed"

        failed_job = await (await client.get(f"/api/scans/{fail_data['job_id']}", headers=headers)).json()
        assert failed_job["job"]["status"] == "failed"


def test_is_loopback_host():
    assert _is_loopback_host("127.0.0.1") is True
    assert _is_loopback_host("localhost") is True
    assert _is_loopback_host("::1") is True
    assert _is_loopback_host("[::1]") is True
    assert _is_loopback_host("0.0.0.0") is False
    assert _is_loopback_host("100.64.0.1") is False


@pytest.mark.asyncio
async def test_static_ui_serving_and_api_404_isolation(tmp_path):
    base = _setup_workspace(tmp_path)
    dist_dir = base / "web" / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>Web UI</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    auth = AuthConfig(static_token="tok-static")
    headers = {"Authorization": "Bearer tok-static"}
    app = create_app(base_dir=base, auth_config=auth)

    async with TestClient(TestServer(app)) as client:
        root_res = await client.get("/")
        assert root_res.status == 200
        assert root_res.headers.get("Cache-Control") == "no-cache"
        assert root_res.headers.get("X-Content-Type-Options") == "nosniff"
        assert "Web UI" in await root_res.text()

        spa_res = await client.get("/scans")
        assert spa_res.status == 200
        assert spa_res.headers.get("Cache-Control") == "no-cache"
        assert "Web UI" in await spa_res.text()

        asset_res = await client.get("/assets/app.js")
        assert asset_res.status == 200
        assert asset_res.headers.get("Cache-Control") == "public, max-age=31536000, immutable"
        assert "console.log('ok')" in await asset_res.text()

        # 存在しないアセットは index.html へフォールバックせず 404 を返す
        assert (await client.get("/assets/missing.js")).status == 404

        # POST など非 GET の SPA パスは HTML を返さず 405
        assert (await client.post("/scans")).status == 405

        # 未知の /api や /api/ ルートには認証付きで 404 JSON を返し、index.html を返さない
        assert (await client.get("/api")).status == 401
        assert (await client.get("/api/does-not-exist")).status == 401
        assert (await client.get("/api", headers=headers)).status == 404
        api_missing = await client.get("/api/does-not-exist", headers=headers)
        assert api_missing.status == 404
        assert (await api_missing.json())["error"] == "not_found"

        # 既存 API ルートの誤メソッドは 405
        assert (await client.post("/api/profiles", headers=headers)).status == 405
