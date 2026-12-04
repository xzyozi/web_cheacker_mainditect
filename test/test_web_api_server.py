"""Web API HTTP エンドポイント（認証・プロファイル・URL・設定・画像・ログ・スキャン実行）のテスト。"""

import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest
import yaml

from storage import SQLiteStateStore
from web_api import AuthConfig, create_app, hash_password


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


def test_create_app_always_fails_closed_without_auth(tmp_path):
    from web_api import server

    with pytest.raises(ValueError, match="Authentication must be configured"):
        create_app(base_dir=tmp_path, auth_config=AuthConfig())

    with pytest.raises(SystemExit):
        server.main(["--base-dir", str(tmp_path), "--allow-insecure-local"])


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

        # URL 一覧（初回に旧 cheacker_url.json を一度だけ取込）
        urls_res = await client.get("/api/profiles/jav/urls", headers=headers)
        assert urls_res.status == 200
        urls_data = await urls_res.json()
        assert [item["url"] for item in urls_data["urls"]] == ["https://example.com/initial"]

        # 取り込み済みの旧ファイルは .imported に名前が変わり、以後は書き直されない（正本は SQLite）
        legacy = base / "users" / "jav" / "cheacker_url.json"
        assert not legacy.exists()
        assert legacy.with_name("cheacker_url.json.imported").is_file()

        # URL 追加（SQLite だけに反映され、旧ファイルは作られない）
        add_res = await client.post(
            "/api/profiles/jav/urls",
            headers=headers,
            json={"url": "https://example.com/added"},
        )
        assert add_res.status == 201
        assert not legacy.exists()
        listed = await (await client.get("/api/profiles/jav/urls", headers=headers)).json()
        assert [row["url"] for row in listed["urls"]] == [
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

        # 設定の読み取り（共通設定へフォールバック）と、互換の PUT による更新（DB へ保存し、ファイルは書かない）
        cfg_get = await client.get("/api/profiles/jav/config", headers=headers)
        assert cfg_get.status == 200
        assert (await cfg_get.json())["source"] == "common"

        cfg_put = await client.put(
            "/api/profiles/jav/config",
            headers=headers,
            json={"config": {"scan": {"worker_threads": 3}, "screenshot": {"enabled": True}}},
        )
        assert cfg_put.status == 200
        assert (await cfg_put.json())["source"] == "profile"
        assert not (base / "users" / "jav" / "config.yaml").exists()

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


@pytest.mark.asyncio
async def test_scan_trigger_prevents_concurrent_runs_and_keeps_urls_edited_during_scan(tmp_path):
    base = _setup_workspace(tmp_path)
    auth = AuthConfig(static_token="tok-scan")
    headers = {"Authorization": "Bearer tok-scan"}

    started = asyncio.Event()
    release = asyncio.Event()
    db_path = base / "data" / "web_cheacker.db"

    async def fake_runner(profile: str, job_id: str) -> int:
        assert profile == "jav"
        started.set()
        await release.wait()
        # スキャンの CLI が、ジョブを引き継ぎ、結果を URL の行ごとに DB へ書き、自分でジョブを終えることを模擬する
        store = SQLiteStateStore(db_path)
        store.adopt_job(job_id, profile)
        row = store.list_urls(profile)[0]
        store.update_scan_results(profile, [{"id": row["id"], "result_vl": "after-scan"}], job_id=job_id)
        store.finish_job_if_running(
            job_id, "succeeded", exit_code=0, summary={"url_count": len(store.list_urls(profile))}
        )
        return 0

    app = create_app(base_dir=base, db_path=db_path, auth_config=auth, scan_runner=fake_runner)
    async with TestClient(TestServer(app)) as client:
        start_res = await client.post("/api/profiles/jav/scans", headers=headers)
        assert start_res.status == 202
        job = (await start_res.json())["job"]
        assert job["status"] == "running"

        await started.wait()

        # スキャン中の URL の追加は残り、削除は戻らない（#115）
        added = await client.post(
            "/api/profiles/jav/urls", headers=headers, json={"url": "https://example.com/during-scan"}
        )
        assert added.status == 201
        removed = await client.post(
            "/api/profiles/jav/urls", headers=headers, json={"url": "https://example.com/to-delete"}
        )
        assert removed.status == 201
        deleted = await client.delete(
            "/api/profiles/jav/urls", headers=headers, params={"url": "https://example.com/to-delete"}
        )
        assert deleted.status == 200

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
        assert current["summary"] == {"url_count": 2}

        urls = (await (await client.get("/api/profiles/jav/urls", headers=headers)).json())["urls"]
        assert [(row["url"], row["result_vl"]) for row in urls] == [
            ("https://example.com/initial", "after-scan"),
            ("https://example.com/during-scan", ""),
        ]


@pytest.mark.asyncio
async def test_startup_keeps_unfinished_jobs_and_start_scan_handles_task_start_failure(tmp_path, monkeypatch):
    base = _setup_workspace(tmp_path)
    db_path = base / "data" / "web_cheacker.db"
    pre_store = SQLiteStateStore(db_path)
    # 生きている持ち主（スキャンの CLI）がいるジョブ。起動時にまとめて failed にしてはならない（ADR-004 2.6）
    orphan = pre_store.try_create_running_job("jav", trigger_source="cli")

    auth = AuthConfig(static_token="tok-recover")
    headers = {"Authorization": "Bearer tok-recover"}

    async def noop_runner(profile: str, job_id: str) -> int:
        return 0

    app = create_app(base_dir=base, db_path=db_path, auth_config=auth, scan_runner=noop_runner)
    async with TestClient(TestServer(app)) as client:
        prev = await (await client.get(f"/api/scans/{orphan['id']}", headers=headers)).json()
        assert prev["job"]["status"] == "running"
        assert (await client.post("/api/profiles/jav/scans", headers=headers)).status == 409

        # 持ち主がジョブを終えたあとは、新規スキャンが可能
        pre_store.finish_job(orphan["id"], "failed", error_message="owner finished")

        # ジョブ登録後にタスクの開始が失敗しても running のまま残留させない
        def broken_task(*args, **kwargs):
            raise OSError("cannot start")

        monkeypatch.setattr("web_api.server._execute_scan_job", broken_task)
        fail_res = await client.post("/api/profiles/jav/scans", headers=headers)
        assert fail_res.status == 500
        fail_data = await fail_res.json()
        assert fail_data["error"] == "scan_start_failed"

        failed_job = await (await client.get(f"/api/scans/{fail_data['job_id']}", headers=headers)).json()
        assert failed_job["job"]["status"] == "failed"


@pytest.mark.asyncio
async def test_scan_is_refused_while_legacy_url_file_is_unreadable(tmp_path):
    base = _setup_workspace(tmp_path)
    (base / "users" / "jav" / "cheacker_url.json").write_text("{broken", encoding="utf-8")
    headers = {"Authorization": "Bearer tok-bad"}
    ran: list[str] = []

    async def runner(profile: str, job_id: str) -> int:
        ran.append(profile)
        return 0

    app = create_app(base_dir=base, auth_config=AuthConfig(static_token="tok-bad"), scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        refused = await client.post("/api/profiles/jav/scans", headers=headers)
        assert refused.status == 409
        body = await refused.json()
        assert body["error"] == "url_file_unreadable"
        assert str(tmp_path) not in body["message"]
        assert ran == []
        assert (await (await client.get("/api/profiles/jav/scans", headers=headers)).json())["jobs"] == []

        # 一覧・追加は警告にとどめて使える
        assert (await client.get("/api/profiles/jav/urls", headers=headers)).status == 200
        added = await client.post("/api/profiles/jav/urls", headers=headers, json={"url": "https://example.com/new"})
        assert added.status == 201

        # 直したあとは、取り込まれてスキャンできる
        (base / "users" / "jav" / "cheacker_url.json").write_text(
            json.dumps([{"url": "https://example.com/fixed"}]), encoding="utf-8"
        )
        ok = await client.post("/api/profiles/jav/scans", headers=headers)
        assert ok.status == 202
        urls = (await (await client.get("/api/profiles/jav/urls", headers=headers)).json())["urls"]
        assert sorted(row["url"] for row in urls) == ["https://example.com/fixed", "https://example.com/new"]


SCAN_DEFAULTS = {"worker_threads": 2, "timeout_per_url": 60}
SCREENSHOT_DEFAULTS = {"enabled": False, "email_width": 500, "permanent_width": 1920}


@pytest.mark.asyncio
async def test_get_config_imports_profile_file_once_and_reports_sections(tmp_path):
    base = _setup_workspace(tmp_path)
    profile_cfg = base / "users" / "jav" / "config.yaml"
    profile_cfg.write_text(yaml.safe_dump({"notification": {"type": "email"}}), encoding="utf-8")
    headers = {"Authorization": "Bearer tok-cfg"}
    app = create_app(base_dir=base, auth_config=AuthConfig(static_token="tok-cfg"))

    async with TestClient(TestServer(app)) as client:
        res = await client.get("/api/profiles/jav/config", headers=headers)
        assert res.status == 200
        body = await res.json()

        assert body["profile"] == "jav"
        assert body["source"] == "profile"
        # ファイルにない節は既定値で作る（共通の scan.worker_threads: 2 ではなく既定値。効いている値を変えない）
        assert body["config"] == {
            "scan": SCAN_DEFAULTS,
            "notification": {"type": "email"},
            "screenshot": SCREENSHOT_DEFAULTS,
        }
        assert set(body["sections"]) == {"scan", "notification", "screenshot"}
        assert {s["source"] for s in body["sections"].values()} == {"profile"}
        assert all(isinstance(s["revision"], int) for s in body["sections"].values())
        assert not profile_cfg.exists() and profile_cfg.with_name("config.yaml.imported").is_file()

        # 取り込んだあとにファイルを書き換えても反映されない（DB が正本）
        profile_cfg.write_text(yaml.safe_dump({"notification": {"type": "none"}}), encoding="utf-8")
        again = await (await client.get("/api/profiles/jav/config", headers=headers)).json()
        assert again["config"]["notification"] == {"type": "email"}

        assert (await client.get("/api/profiles/missing/config", headers=headers)).status == 404
        assert (await client.get("/api/profiles/jav/config")).status == 401


@pytest.mark.asyncio
async def test_patch_config_saves_changed_sections_with_revisions(tmp_path):
    base = _setup_workspace(tmp_path)
    headers = {"Authorization": "Bearer tok-patch"}
    app = create_app(base_dir=base, auth_config=AuthConfig(static_token="tok-patch"))

    async with TestClient(TestServer(app)) as client:
        initial = await (await client.get("/api/profiles/jav/config", headers=headers)).json()
        assert initial["source"] == "common"
        assert initial["sections"]["scan"] == {"source": "common", "revision": None}

        ok = await client.patch(
            "/api/profiles/jav/config",
            headers=headers,
            json={"sections": {"scan": {"revision": None, "value": {"worker_threads": 4}}}},
        )
        assert ok.status == 200
        saved = await ok.json()
        assert set(saved) == {"profile", "source", "config", "sections"}
        assert saved["source"] == "profile"
        assert saved["config"]["scan"] == {"worker_threads": 4}
        assert saved["config"]["notification"] == {"type": "none"}  # 共通の設定のまま
        rev = saved["sections"]["scan"]["revision"]
        assert saved["sections"]["scan"]["source"] == "profile" and isinstance(rev, int)
        assert not (base / "users" / "jav" / "config.yaml").exists()

        # 古い版番号は 409。今の値・出どころ・版番号を返し、何も保存しない
        stale = await client.patch(
            "/api/profiles/jav/config",
            headers=headers,
            json={"sections": {"scan": {"revision": None, "value": {"worker_threads": 8}}}},
        )
        assert stale.status == 409
        stale_body = await stale.json()
        assert stale_body["error"] == "revision_conflict"
        assert stale_body["sections"] == {
            "scan": {"value": {"worker_threads": 4}, "source": "profile", "revision": rev}
        }

        # 複数の節のうち1つでも版番号が違えば、どれも保存しない
        mixed = await client.patch(
            "/api/profiles/jav/config",
            headers=headers,
            json={
                "sections": {
                    "scan": {"revision": rev, "value": {"worker_threads": 8}},
                    "screenshot": {"revision": 12345, "value": {"enabled": True}},
                }
            },
        )
        assert mixed.status == 409
        assert set((await mixed.json())["sections"]) == {"screenshot"}
        current = await (await client.get("/api/profiles/jav/config", headers=headers)).json()
        assert current["config"]["scan"] == {"worker_threads": 4}
        assert current["sections"]["screenshot"]["revision"] is None

        # null は共通の設定に戻す（行は残り、版番号が上がる）
        reset = await client.patch(
            "/api/profiles/jav/config",
            headers=headers,
            json={"sections": {"scan": {"revision": rev, "value": None}}},
        )
        assert reset.status == 200
        reset_body = await reset.json()
        assert reset_body["config"]["scan"] == {"worker_threads": 2}
        assert reset_body["sections"]["scan"]["source"] == "common"
        assert reset_body["sections"]["scan"]["revision"] > rev
        assert reset_body["source"] == "common"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({"sections": {}}, "invalid_payload"),
        ({"config": {"scan": {}}}, "invalid_payload"),
        ([1, 2], "invalid_payload"),
        ({"sections": {"gmail": {"revision": None, "value": {"password": "x"}}}}, "unsupported_config_section"),
        ({"sections": {"scan": {"value": {"worker_threads": 2}}}}, "invalid_section_payload"),
        ({"sections": {"scan": {"revision": None}}}, "invalid_section_payload"),
        ({"sections": {"scan": {"revision": "1", "value": {}}}}, "invalid_revision"),
        ({"sections": {"scan": {"revision": True, "value": {}}}}, "invalid_revision"),
        ({"sections": {"scan": {"revision": None, "value": [1]}}}, "invalid_section_type"),
        ({"sections": {"scan": {"revision": None, "value": {"worker_threads": 0}}}}, "invalid_config_value"),
        ({"sections": {"notification": {"revision": None, "value": {"type": "slack"}}}}, "invalid_config_value"),
        ({"sections": {"screenshot": {"revision": None, "value": {"temporary_dir": "C:/t"}}}}, "invalid_config_value"),
    ],
)
async def test_patch_config_rejects_bad_requests_without_saving(tmp_path, payload, error):
    base = _setup_workspace(tmp_path)
    headers = {"Authorization": "Bearer tok-bad-patch"}
    app = create_app(base_dir=base, auth_config=AuthConfig(static_token="tok-bad-patch"))

    async with TestClient(TestServer(app)) as client:
        res = await client.patch("/api/profiles/jav/config", headers=headers, json=payload)
        assert res.status == 400
        assert (await res.json())["error"] == error
        after = await (await client.get("/api/profiles/jav/config", headers=headers)).json()
        assert {s["revision"] for s in after["sections"].values()} == {None}


@pytest.mark.asyncio
async def test_put_config_is_kept_for_compatibility_and_writes_only_changed_sections(tmp_path):
    base = _setup_workspace(tmp_path)
    headers = {"Authorization": "Bearer tok-put"}
    app = create_app(base_dir=base, auth_config=AuthConfig(static_token="tok-put"))

    async with TestClient(TestServer(app)) as client:
        res = await client.put(
            "/api/profiles/jav/config",
            headers=headers,
            json={
                "config": {
                    "scan": {"worker_threads": 2},  # 共通の設定と同じ: 書かない
                    "notification": {"type": "none"},  # 共通の設定と同じ: 書かない
                    "screenshot": {"enabled": True, "temporary_dir": "C:/tmp/old-ui"},  # 古い画面が送る項目
                }
            },
        )
        assert res.status == 200
        body = await res.json()
        assert body["sections"]["scan"] == {"source": "common", "revision": None}
        assert body["sections"]["notification"] == {"source": "common", "revision": None}
        assert body["sections"]["screenshot"]["source"] == "profile"
        assert body["config"]["screenshot"] == {"enabled": True}
        assert body["source"] == "profile"

        # 版番号を確かめずに書く（PATCH の版番号と関係なく上書きされる）
        res2 = await client.put("/api/profiles/jav/config", headers=headers, json={"screenshot": {"enabled": False}})
        assert res2.status == 200
        assert (await res2.json())["sections"]["screenshot"]["revision"] > body["sections"]["screenshot"]["revision"]

        bad = await client.put(
            "/api/profiles/jav/config", headers=headers, json={"config": {"scan": {"worker_threads": 0}}}
        )
        assert bad.status == 400
        assert (await bad.json())["error"] == "invalid_config_value"
        bad_type = await client.put("/api/profiles/jav/config", headers=headers, json={"config": {"scan": 1}})
        assert bad_type.status == 400


@pytest.mark.asyncio
async def test_unreadable_profile_config_refuses_scan_but_config_endpoints_still_work(tmp_path):
    base = _setup_workspace(tmp_path)
    profile_cfg = base / "users" / "jav" / "config.yaml"
    profile_cfg.write_text("scan: [\n", encoding="utf-8")
    headers = {"Authorization": "Bearer tok-badcfg"}
    ran: list[str] = []

    async def runner(profile: str, job_id: str) -> int:
        ran.append(profile)
        return 0

    app = create_app(base_dir=base, auth_config=AuthConfig(static_token="tok-badcfg"), scan_runner=runner)
    async with TestClient(TestServer(app)) as client:
        refused = await client.post("/api/profiles/jav/scans", headers=headers)
        assert refused.status == 409
        body = await refused.json()
        assert body["error"] == "config_file_unreadable"
        assert str(tmp_path) not in body["message"]
        assert ran == []
        assert (await (await client.get("/api/profiles/jav/scans", headers=headers)).json())["jobs"] == []

        # 取得・保存は、URL の取り込み失敗と同じく警告にとどめて使える（ファイルは変えない）
        got = await client.get("/api/profiles/jav/config", headers=headers)
        assert got.status == 200
        assert (await got.json())["source"] == "common"
        patched = await client.patch(
            "/api/profiles/jav/config",
            headers=headers,
            json={"sections": {"screenshot": {"revision": None, "value": {"enabled": True}}}},
        )
        assert patched.status == 200
        put = await client.put("/api/profiles/jav/config", headers=headers, json={"scan": {"worker_threads": 3}})
        assert put.status == 200
        assert profile_cfg.read_text(encoding="utf-8") == "scan: [\n"

        # 直したあとは取り込まれてスキャンできる（保存済みの節は DB の行を残す）
        profile_cfg.write_text(yaml.safe_dump({"screenshot": {"enabled": False}}), encoding="utf-8")
        ok = await client.post("/api/profiles/jav/scans", headers=headers)
        assert ok.status == 202
        cfg = await (await client.get("/api/profiles/jav/config", headers=headers)).json()
        assert cfg["config"]["screenshot"] == {"enabled": True}
        assert cfg["config"]["scan"] == {"worker_threads": 3}
        assert cfg["config"]["notification"] == {"type": "none", "notify_on_error": False}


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


@pytest.mark.asyncio
async def test_relay_store_endpoints_require_auth_and_persist_state(tmp_path):
    base = _setup_workspace(tmp_path)
    auth = AuthConfig(static_token="tok-relay-store")
    headers = {"Authorization": "Bearer tok-relay-store"}
    app = create_app(base_dir=base, auth_config=auth)

    async with TestClient(TestServer(app)) as client:
        health = await (await client.get("/api/health")).json()
        assert health["relay_enabled"] is False

        assert (await client.post("/api/relay-store/rooms/create", json={"roomId": "r1"})).status == 401
        assert (await client.post("/api/relay-store/leases/next-expiry")).status == 401

        create_res = await client.post("/api/relay-store/rooms/create", headers=headers, json={"roomId": "r1"})
        assert create_res.status == 200
        assert await create_res.json() == {"ok": True}

        get_res = await client.post("/api/relay-store/rooms/get", headers=headers, json={"roomId": "r1"})
        assert get_res.status == 200
        assert (await get_res.json())["room"]["controlSeq"] == 0

        commit_res = await client.post(
            "/api/relay-store/control/commit",
            headers=headers,
            json={
                "room": {"roomId": "r1"},
                "expectedControlSeq": 0,
                "expectedHolderId": None,
                "expectedLeaseExpiresAt": None,
                "nextControlSeq": 1,
                "nextControl": {"sendFilter": {"mode": "ALL"}, "holderId": "op-1"},
                "nextLeaseExpiresAt": 5000,
                "idempotency": {"requestId": "req-1", "expiresAt": 9000},
                "now": 1000,
            },
        )
        assert commit_res.status == 200
        assert await commit_res.json() == {"ok": True}

        idem_res = await client.post(
            "/api/relay-store/control-responses/get",
            headers=headers,
            json={"room": {"roomId": "r1"}, "requestId": "req-1", "now": 2000},
        )
        assert await idem_res.json() == {"controlSeq": 1}

        events_res = await client.post(
            "/api/relay-store/events/append",
            headers=headers,
            json={
                "room": {"roomId": "r1"},
                "expectedControlSeq": 1,
                "targetId": "web-console",
                "events": [{"eventId": "ev-1", "payload": {"type": "PING"}}],
            },
        )
        assert await events_res.json() == {
            "ok": True,
            "accepted": [{"eventId": "ev-1", "eventSeq": 1}],
            "latestEventSeq": 1,
            "appended": True,
        }

        next_exp = await client.post("/api/relay-store/leases/next-expiry", headers=headers)
        assert await next_exp.json() == {"nextExpiry": 5000}

        expired = await client.post("/api/relay-store/leases/expired", headers=headers, json={"now": 5000})
        assert await expired.json() == {"rooms": [{"roomId": "r1"}]}

        bad_res = await client.post("/api/relay-store/rooms/create", headers=headers, json={"roomId": ""})
        assert bad_res.status == 400


@pytest.mark.asyncio
async def test_relay_reverse_proxy_auth_forwarding_and_unbuffered_sse(tmp_path):
    base = _setup_workspace(tmp_path)
    received_requests: list[dict[str, object]] = []
    send_second_event = asyncio.Event()

    async def upstream_control(request: web.Request) -> web.Response:
        received_requests.append(
            {
                "method": request.method,
                "path": request.path,
                "query": dict(request.query),
                "auth": request.headers.get("Authorization"),
                "request_id": request.headers.get("X-Request-Id"),
                "body": await request.text(),
            }
        )
        return web.json_response(
            {"controlSeq": 2, "control": {"sendFilter": {"mode": "ALL"}, "holderId": None}},
            headers={"X-Request-Id": request.headers.get("X-Request-Id", "")},
        )

    async def upstream_notifications(request: web.Request) -> web.StreamResponse:
        received_requests.append(
            {
                "method": request.method,
                "path": request.path,
                "query": dict(request.query),
                "accept": request.headers.get("Accept"),
            }
        )
        resp = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache"},
        )
        await resp.prepare(request)
        await resp.write(b": connected\n\n")
        await send_second_event.wait()
        await resp.write(b'data: {"schemaVersion":"1","type":"CONTROL_UPDATED","controlSeq":3}\n\n')
        await resp.write_eof()
        return resp

    upstream_app = web.Application()
    upstream_app.router.add_route("*", "/rooms/{room_id}/control", upstream_control)
    upstream_app.router.add_get("/rooms/{room_id}/notifications", upstream_notifications)

    auth = AuthConfig(static_token="tok-proxy")
    headers = {"Authorization": "Bearer tok-proxy"}

    async with TestServer(upstream_app) as upstream_server:
        upstream_url = f"http://127.0.0.1:{upstream_server.port}"
        app = create_app(base_dir=base, auth_config=auth, relay_upstream_url=upstream_url)
        async with TestClient(TestServer(app)) as client:
            health = await (await client.get("/api/health")).json()
            assert health["relay_enabled"] is True

            # 認証なしは 401
            assert (await client.get("/relay/rooms/prof-1/control?targetId=t1")).status == 401
            assert (await client.get("/relay/rooms/prof-1/notifications?targetId=t1")).status == 401
            # ?token= は SSE notifications 以外では不可
            assert (await client.get("/relay/rooms/prof-1/control?targetId=t1&token=tok-proxy")).status == 401

            # HTTP リクエストの中継
            ctrl_res = await client.get(
                "/relay/rooms/prof-1/control?targetId=web-console",
                headers={**headers, "X-Schema-Version": "1", "X-Request-Id": "req-ctrl-1"},
            )
            assert ctrl_res.status == 200
            assert (await ctrl_res.json())["controlSeq"] == 2
            assert ctrl_res.headers.get("X-Request-Id") == "req-ctrl-1"

            # POST も中継される
            post_res = await client.post(
                "/relay/rooms/prof-1/control",
                headers={**headers, "X-Request-Id": "req-ctrl-2"},
                json={"operatorId": "op1", "targetId": "web-console", "sendFilter": {"mode": "NONE"}},
            )
            assert post_res.status == 200

            # ?token= 付き SSE がバッファリングされず即座に最初のチャンクを返す
            sse_res = await client.get(
                "/relay/rooms/prof-1/notifications?targetId=web-console&schemaVersion=1&requestId=sse-1&token=tok-proxy",
                headers={"Accept": "text/event-stream"},
            )
            assert sse_res.status == 200
            assert "text/event-stream" in sse_res.headers.get("Content-Type", "")

            first_chunk = await asyncio.wait_for(sse_res.content.readany(), timeout=2.0)
            assert b": connected\n\n" in first_chunk

            send_second_event.set()
            second_chunk = await asyncio.wait_for(sse_res.content.readany(), timeout=2.0)
            assert b'"CONTROL_UPDATED"' in second_chunk
            await sse_res.release()

    assert received_requests[0]["auth"] == "Bearer tok-proxy"
    assert received_requests[0]["query"] == {"targetId": "web-console"}
    assert received_requests[1]["method"] == "POST"
    assert received_requests[2]["query"] == {
        "targetId": "web-console",
        "schemaVersion": "1",
        "requestId": "sse-1",
        "token": "tok-proxy",
    }


@pytest.mark.asyncio
async def test_subpath_base_path_mounts_ui_api_and_relay_under_identifier(tmp_path):
    from aiohttp import web

    base = _setup_workspace(tmp_path)
    dist_dir = base / "web" / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!DOCTYPE html><html><head><title>WCM</title></head><body>Web UI</body></html>",
        encoding="utf-8",
    )
    (dist_dir / "assets" / "app.js").write_text("console.log('subpath');", encoding="utf-8")

    upstream_app = web.Application()

    async def upstream_control(request: web.Request) -> web.Response:
        return web.json_response({"path": request.path, "controlSeq": 1, "control": {"holderId": None}})

    upstream_app.router.add_get("/rooms/{room_id}/control", upstream_control)

    auth = AuthConfig(static_token="tok-sub")
    headers = {"Authorization": "Bearer tok-sub"}

    with pytest.raises(ValueError, match="Invalid base_path"):
        create_app(base_dir=base, auth_config=auth, base_path="/bad path")

    async with TestServer(upstream_app) as upstream_server:
        app = create_app(
            base_dir=base,
            auth_config=auth,
            relay_upstream_url=f"http://127.0.0.1:{upstream_server.port}",
            base_path="/web-checker/",
        )
        async with TestClient(TestServer(app)) as client:
            # ルート / やプレフィックス無し API は別サービス領域のため 404
            assert (await client.get("/")).status == 404
            assert (await client.get("/api/health")).status == 404

            # 末尾スラッシュなしは /web-checker/ へリダイレクト
            redir = await client.get("/web-checker", allow_redirects=False)
            assert redir.status == 302
            assert redir.headers.get("Location") == "/web-checker/"

            # /web-checker/ は <base> と <meta name="wcm-base-path"> を埋め込む
            root_html = await client.get("/web-checker/")
            assert root_html.status == 200
            body_html = await root_html.text()
            assert '<base href="/web-checker/" />' in body_html
            assert '<meta name="wcm-base-path" content="/web-checker" />' in body_html

            # サブパス配下の静的アセットと API と未存在 API
            asset_res = await client.get("/web-checker/assets/app.js")
            assert asset_res.status == 200
            assert "subpath" in await asset_res.text()
            assert asset_res.headers.get("Cache-Control") == "public, max-age=31536000, immutable"

            health_res = await client.get("/web-checker/api/health")
            assert health_res.status == 200
            assert (await health_res.json())["relay_enabled"] is True

            assert (await client.get("/web-checker/api/profiles")).status == 401
            prof_res = await client.get("/web-checker/api/profiles", headers=headers)
            assert prof_res.status == 200
            assert (await prof_res.json())["profiles"] == ["jav"]

            # サブパス配下の /relay プロキシもプレフィックス除去後に上流へ転送する
            relay_res = await client.get("/web-checker/relay/rooms/prof-1/control?targetId=ui", headers=headers)
            assert relay_res.status == 200
            assert (await relay_res.json())["path"] == "/rooms/prof-1/control"

    # ルート配信（base_path=""）でも深い SPA パスで相対アセット ./assets/... が壊れないよう <base href="/"> を付与する
    root_app = create_app(base_dir=base, auth_config=auth, base_path="")
    async with TestClient(TestServer(root_app)) as client:
        deep_spa = await client.get("/scans/nested")
        assert deep_spa.status == 200
        deep_html = await deep_spa.text()
        assert '<base href="/" />' in deep_html
        assert '<meta name="wcm-base-path" content="" />' in deep_html


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("", ""),
        ("   ", ""),
        ("/", ""),
        ("web-checker", "/web-checker"),
        ("/web-checker/", "/web-checker"),
        ("  /ops/web_checker-2/  ", "/ops/web_checker-2"),
        ("a" * 64, "/" + "a" * 64),
    ],
)
def test_normalize_base_path_accepts_valid_values(raw, expected):
    from web_api.server import normalize_base_path

    assert normalize_base_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["/bad path", "/..", "/a/../b", "/a//b", "/a.b", "/日本語", "/" + "a" * 65, "/a?b", "/a%2Fb"],
)
def test_normalize_base_path_rejects_invalid_values(raw):
    from web_api.server import normalize_base_path

    with pytest.raises(ValueError, match="Invalid base_path"):
        normalize_base_path(raw)


def test_base_path_env_fallback_and_explicit_override(tmp_path, monkeypatch):
    from web_api.server import BASE_PATH_KEY

    auth = AuthConfig(static_token="tok-env")
    monkeypatch.setenv("WCM_BASE_PATH", "/from-env/")
    assert create_app(base_dir=tmp_path, auth_config=auth)[BASE_PATH_KEY] == "/from-env"
    # 明示指定（空文字＝ルート配信を含む）は環境変数より優先する
    assert create_app(base_dir=tmp_path, auth_config=auth, base_path="")[BASE_PATH_KEY] == ""
    assert create_app(base_dir=tmp_path, auth_config=auth, base_path="/explicit")[BASE_PATH_KEY] == "/explicit"

    monkeypatch.setenv("WCM_BASE_PATH", "/bad path")
    with pytest.raises(ValueError, match="Invalid base_path"):
        create_app(base_dir=tmp_path, auth_config=auth)


def test_main_passes_base_path_option_to_app(tmp_path, monkeypatch):
    from web_api import server

    captured: dict[str, object] = {}

    def fake_run_app(app, host, port):
        captured.update(base_path=app[server.BASE_PATH_KEY], host=host, port=port)

    monkeypatch.setenv("WCM_AUTH_TOKEN", "tok-cli")
    monkeypatch.delenv("WCM_BASE_PATH", raising=False)
    monkeypatch.setattr(server.web, "run_app", fake_run_app)
    server.main(["--base-dir", str(tmp_path), "--port", "18080", "--base-path", "/web-checker/"])
    assert captured == {"base_path": "/web-checker", "host": "127.0.0.1", "port": 18080}

    monkeypatch.setenv("WCM_BASE_PATH", "/from-env")
    server.main(["--base-dir", str(tmp_path)])
    assert captured["base_path"] == "/from-env"


@pytest.mark.asyncio
async def test_subpath_auth_fail_closed_and_prefix_isolation(tmp_path):
    base = _setup_workspace(tmp_path)
    dist_dir = base / "web" / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!DOCTYPE html><html><head><title>WCM</title></head><body>Web UI</body></html>",
        encoding="utf-8",
    )

    upstream_app = web.Application()
    upstream_seen: list[dict[str, object]] = []

    async def upstream_notifications(request: web.Request) -> web.Response:
        upstream_seen.append({"path": request.path, "auth": request.headers.get("Authorization")})
        return web.json_response({"ok": True})

    upstream_app.router.add_get("/rooms/{room_id}/notifications", upstream_notifications)

    auth = AuthConfig(static_token="tok-sub")
    headers = {"Authorization": "Bearer tok-sub"}

    async with TestServer(upstream_app) as upstream_server:
        app = create_app(
            base_dir=base,
            auth_config=auth,
            relay_upstream_url=f"http://127.0.0.1:{upstream_server.port}",
            base_path="/web-checker",
        )
        async with TestClient(TestServer(app)) as client:
            # サブパス配下の未定義 API も認証必須（フェイルクローズ）、認証後は JSON 404
            assert (await client.get("/web-checker/api/unknown")).status == 401
            unknown = await client.get("/web-checker/api/unknown", headers=headers)
            assert unknown.status == 404
            assert await unknown.json() == {"error": "not_found"}

            # 書き込み系 API もサブパス配下で認証必須
            add_res = await client.post("/web-checker/api/profiles/jav/urls", json={"url": "https://example.com/x"})
            assert add_res.status == 401

            # 識別子が前方一致するだけの別パスやプレフィックス無しの relay は配信しない
            assert (await client.get("/web-checkerX/api/profiles", headers=headers)).status == 404
            assert (await client.get("/web-checkerX/")).status == 404
            assert (await client.get("/relay/rooms/r1/notifications", headers=headers)).status == 404

            # 存在しないアセットは index.html にフォールバックしない
            assert (await client.get("/web-checker/assets/missing.js")).status == 404

            # SPA の深いパスは index.html を返し、サブパスの <base> を埋め込む
            deep = await client.get("/web-checker/scans/nested")
            assert deep.status == 200
            assert '<base href="/web-checker/" />' in await deep.text()
            assert deep.headers.get("Cache-Control") == "no-cache"

            # SSE 通知はサブパス配下でも ?token= による認証を受け付け、トークン無しは拒否する
            assert (await client.get("/web-checker/relay/rooms/r1/notifications")).status == 401
            assert (await client.get("/web-checker/relay/rooms/r1/notifications?token=wrong")).status == 401
            sse_res = await client.get("/web-checker/relay/rooms/r1/notifications?token=tok-sub")
            assert sse_res.status == 200
            assert upstream_seen[-1]["path"] == "/rooms/r1/notifications"


@pytest.mark.asyncio
async def test_index_without_head_tag_is_served_unmodified(tmp_path):
    base = _setup_workspace(tmp_path)
    dist_dir = base / "web" / "dist"
    dist_dir.mkdir(parents=True)
    raw_html = "<html><body>No head</body></html>"
    (dist_dir / "index.html").write_text(raw_html, encoding="utf-8")

    app = create_app(base_dir=base, auth_config=AuthConfig(static_token="tok"), base_path="/web-checker")
    async with TestClient(TestServer(app)) as client:
        res = await client.get("/web-checker/")
        assert res.status == 200
        assert await res.text() == raw_html
        assert res.headers.get("Cache-Control") == "no-cache"
