"""SQLite 存储：题库主表 + 选项/知识点/图像/审核日志。

用 PRAGMA user_version 做迁移版本，不引入 ORM。运行时目录由 GEOBANK_DATA_DIR 决定
（容器内为 /data），单文件备份 = 拷走 geobank.db*。
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import settings

log = logging.getLogger("geobank.db")

SCHEMA_VERSION = 6

# 版本 → 需按序执行的 SQL。v2 仅新增 assets 表，已由 BASE_SQL 的 IF NOT EXISTS 覆盖，故留空；
# 将来需要改列/搬数据时在这里加 (版本号, [语句...])。
MIGRATIONS: dict[int, list[str]] = {}

BASE_SQL = """
CREATE TABLE IF NOT EXISTS questions (
    id             TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    content        TEXT NOT NULL,
    answer         TEXT NOT NULL,
    analysis       TEXT,
    difficulty     INTEGER NOT NULL CHECK (difficulty BETWEEN 1 AND 5),
    question_type  TEXT NOT NULL,
    source         TEXT NOT NULL,
    source_ref     TEXT,
    status         TEXT NOT NULL DEFAULT 'draft'
                   CHECK (status IN ('draft', 'reviewed', 'published', 'archived')),
    content_hash   TEXT NOT NULL UNIQUE,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_questions_status_difficulty
    ON questions (status, difficulty);

CREATE TABLE IF NOT EXISTS question_options (
    question_id TEXT NOT NULL REFERENCES questions (id) ON DELETE CASCADE,
    label       TEXT NOT NULL,
    content     TEXT NOT NULL,
    position    INTEGER NOT NULL,
    PRIMARY KEY (question_id, label)
);

CREATE TABLE IF NOT EXISTS question_knowledge_points (
    question_id TEXT NOT NULL REFERENCES questions (id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    path_json   TEXT NOT NULL,
    code        TEXT,
    PRIMARY KEY (question_id, position)
);

CREATE INDEX IF NOT EXISTS idx_qkp_code ON question_knowledge_points (code);

CREATE TABLE IF NOT EXISTS question_images (
    question_id       TEXT NOT NULL REFERENCES questions (id) ON DELETE CASCADE,
    position          INTEGER NOT NULL,
    role              TEXT NOT NULL,
    file_path         TEXT,
    asset_id          TEXT,
    caption           TEXT,
    spatial_meta_json TEXT,
    PRIMARY KEY (question_id, position)
);

CREATE TABLE IF NOT EXISTS review_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id TEXT NOT NULL REFERENCES questions (id) ON DELETE CASCADE,
    action      TEXT NOT NULL,
    note        TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_review_log_question ON review_log (question_id);

CREATE TABLE IF NOT EXISTS assets (
    id            TEXT PRIMARY KEY,
    stored_path   TEXT NOT NULL,
    media_type    TEXT NOT NULL,
    size_bytes    INTEGER NOT NULL,
    sha256        TEXT NOT NULL,
    original_name TEXT,
    width         INTEGER,
    height        INTEGER,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_sha256 ON assets (sha256);

CREATE TABLE IF NOT EXISTS practices (
    id              TEXT PRIMARY KEY,
    title           TEXT NOT NULL,
    target_kind     TEXT NOT NULL,
    section_code    TEXT,
    section_name    TEXT,
    unit_code       TEXT,
    volume_code     TEXT,
    volume_label    TEXT,
    knowledge_codes TEXT NOT NULL DEFAULT '[]',
    seed            TEXT,
    quota_json      TEXT NOT NULL DEFAULT '{}',
    item_count      INTEGER NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_practices_created ON practices (created_at DESC);

CREATE TABLE IF NOT EXISTS assessments (
    id              TEXT PRIMARY KEY,
    practice_id     TEXT,
    title           TEXT NOT NULL,
    class_name      TEXT,
    source_filename TEXT,
    student_count   INTEGER NOT NULL DEFAULT 0,
    item_count      INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assessments_created ON assessments (created_at DESC);

CREATE TABLE IF NOT EXISTS assessment_items (
    assessment_id TEXT NOT NULL REFERENCES assessments (id) ON DELETE CASCADE,
    student_ref   TEXT NOT NULL,
    question_no   INTEGER NOT NULL,
    correct       INTEGER NOT NULL,
    score         REAL,
    PRIMARY KEY (assessment_id, student_ref, question_no)
);

CREATE INDEX IF NOT EXISTS idx_assessment_items_question
    ON assessment_items (assessment_id, question_no);

CREATE TABLE IF NOT EXISTS import_batches (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    filename    TEXT,
    asset_id    TEXT,
    provider    TEXT,
    media_type  TEXT,
    status      TEXT NOT NULL DEFAULT 'done',
    counts_json TEXT NOT NULL DEFAULT '{}',
    note        TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_import_batches_created ON import_batches (created_at DESC);

CREATE TABLE IF NOT EXISTS coursewares (
    id           TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    kind         TEXT NOT NULL,
    section_code TEXT,
    section_name TEXT,
    unit_code    TEXT,
    volume_code  TEXT,
    volume_label TEXT,
    tags         TEXT NOT NULL DEFAULT '',
    note         TEXT,
    files_json   TEXT NOT NULL DEFAULT '[]',
    status       TEXT NOT NULL DEFAULT 'active'
                 CHECK (status IN ('active', 'archived')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_coursewares_section ON coursewares (section_code);
CREATE INDEX IF NOT EXISTS idx_coursewares_kind ON coursewares (kind);

CREATE TABLE IF NOT EXISTS practice_items (
    practice_id   TEXT NOT NULL REFERENCES practices (id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,
    question_id   TEXT,
    snapshot_json TEXT NOT NULL,
    PRIMARY KEY (practice_id, position)
);
"""


def db_path() -> Path:
    return settings.data_dir / "geobank.db"


def connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path(), timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


@contextmanager
def session():
    connection = connect()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def init_db() -> int:
    """建表并返回当前 schema 版本。

    BASE_SQL 全部是 `CREATE ... IF NOT EXISTS`，因此新增表天然幂等，老库启动即补齐；
    `MIGRATIONS` 只留给"改列/改约束/搬数据"这类真正需要按版本执行的动作。
    """
    with session() as connection:
        connection.executescript(BASE_SQL)
        current = int(connection.execute("PRAGMA user_version").fetchone()[0])
        for version in sorted(MIGRATIONS):
            if current < version:
                for statement in MIGRATIONS[version]:
                    connection.execute(statement)
                log.info("迁移到 schema v%s", version)
                current = version
        if current < SCHEMA_VERSION:
            current = SCHEMA_VERSION
        connection.execute(f"PRAGMA user_version={int(current)}")
        return current


def stats() -> dict:
    with session() as connection:
        rows = connection.execute(
            "SELECT status, COUNT(*) AS n FROM questions GROUP BY status"
        ).fetchall()
        by_status = {row["status"]: row["n"] for row in rows}
        total = sum(by_status.values())
        images = connection.execute(
            "SELECT COUNT(*) FROM question_images WHERE asset_id IS NOT NULL OR file_path IS NOT NULL"
        ).fetchone()[0]
        assets = connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        coursewares = connection.execute("SELECT COUNT(*) FROM coursewares").fetchone()[0]
        practices = connection.execute("SELECT COUNT(*) FROM practices").fetchone()[0]
    return {
        "questions": total,
        "by_status": by_status,
        "images": images,
        "assets": assets,
        "coursewares": coursewares,
        "practices": practices,
    }
