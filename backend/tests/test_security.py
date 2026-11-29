"""远程访问口令门禁与数据库升级安全边界。"""

from __future__ import annotations

import sqlite3

import pytest

from app import db


def test_token_protects_reads_and_writes(client, monkeypatch) -> None:
    monkeypatch.setenv("GEOBANK_ACCESS_TOKEN", "test-token-123")

    assert client.get("/api/info").status_code == 401
    assert client.get("/api/questions").status_code == 401
    assert client.post("/api/questions", json={}).status_code == 401
    assert client.get("/api/info", headers={"X-GeoBank-Token": "wrong"}).status_code == 401

    ok = client.get("/api/info", headers={"X-GeoBank-Token": "test-token-123"})
    assert ok.status_code == 200


def test_health_and_page_injection(client, monkeypatch) -> None:
    monkeypatch.setenv("GEOBANK_ACCESS_TOKEN", "test-token-123")

    # 测试装置会删除 asset_dir，健康检查可能因该项返回 503，但不能被门禁拦成 401
    assert client.get("/api/health").status_code != 401
    page = client.get("/")
    assert page.status_code == 200
    assert "GEOBANK_AUTH_REQUIRED=true" in page.text
    assert "no-store" in page.headers.get("cache-control", "")


def test_future_schema_version_is_refused(tmp_path, monkeypatch) -> None:
    path = tmp_path / "future.db"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version=99")
    connection.close()
    monkeypatch.setattr(db, "db_path", lambda: path)

    with pytest.raises(RuntimeError, match="高于程序支持"):
        db.init_db()


def test_migration_creates_pre_snapshot(tmp_path, monkeypatch) -> None:
    path = tmp_path / "upgrade.db"
    connection = sqlite3.connect(path)
    connection.executescript(db.BASE_SQL)
    connection.execute("PRAGMA user_version=6")
    connection.commit()
    connection.close()
    monkeypatch.setattr(db, "db_path", lambda: path)
    monkeypatch.setattr(db, "SCHEMA_VERSION", 7)
    monkeypatch.setitem(db.MIGRATIONS, 7, ["SELECT 1"])

    assert db.init_db() == 7
    from app.config import settings

    snapshots = list((settings.data_dir / "backups").glob("pre-migration-v6-*.db"))
    assert snapshots, "真正执行迁移前必须留下可回滚快照"
