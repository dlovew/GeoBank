"""备份/恢复脚本：产物结构与往返一致性。"""

from __future__ import annotations

import json
import sqlite3
import zipfile

import backup
import restore

from conftest import question_payload


def test_backup_and_restore_round_trip(client, tmp_path) -> None:
    from app.config import settings

    assert client.post("/api/questions", json=question_payload()).status_code == 200

    assert backup.main(["--data-dir", str(settings.data_dir)]) == 0
    archives = sorted((settings.data_dir / "backups").glob("geobank-*.zip"))
    assert archives, "备份应产出 zip"
    archive = archives[-1]

    with zipfile.ZipFile(archive) as bundle:
        assert "manifest.json" in bundle.namelist()
        assert "geobank.db" in bundle.namelist()
        manifest = json.loads(bundle.read("manifest.json").decode("utf-8"))
    assert manifest["counts"]["questions"] == 1

    target = tmp_path / "restored"
    assert restore.main(["--archive", str(archive), "--data-dir", str(target)]) == 0
    connection = sqlite3.connect(str(target / "geobank.db"))
    try:
        count = connection.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
    finally:
        connection.close()
    assert count == 1


def test_restore_refuses_overwrite(client) -> None:
    from app.config import settings

    assert backup.main(["--data-dir", str(settings.data_dir)]) == 0
    archive = sorted((settings.data_dir / "backups").glob("geobank-*.zip"))[-1]
    assert restore.main(["--archive", str(archive), "--data-dir", str(settings.data_dir)]) == 1
