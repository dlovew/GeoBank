"""SQLite 存储：题库主表 + 选项/知识点/图像/审核日志。

用 PRAGMA user_version 做迁移版本，不引入 ORM。运行时目录由 GEOBANK_DATA_DIR 决定
（容器内为 /data），单文件备份 = 拷走 geobank.db*。
"""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .config import settings

log = logging.getLogger("geobank.db")

SCHEMA_VERSION = 9

# 版本 → 需按序执行的 SQL。v2 仅新增 assets 表，已由 BASE_SQL 的 IF NOT EXISTS 覆盖，故留空；
# 将来需要改列/搬数据时在这里加 (版本号, [语句...])。
MIGRATIONS: dict[int, list[str]] = {
    # v7：材料组。新表由 BASE_SQL 的 IF NOT EXISTS 建；老库这里补 questions 的两列。
    7: [
        "ALTER TABLE questions ADD COLUMN group_id TEXT",
        "ALTER TABLE questions ADD COLUMN group_order INTEGER",
    ],
    # v8：多节组卷。practices 记录全部节 code。
    8: [
        "ALTER TABLE practices ADD COLUMN section_codes_json TEXT NOT NULL DEFAULT '[]'",
    ],
    # v9：题目来源地区与年份，供组卷时按地区/年份优先抽取。
    9: [
        "ALTER TABLE questions ADD COLUMN region TEXT",
        "ALTER TABLE questions ADD COLUMN year INTEGER",
    ],
}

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
    region         TEXT,
    year           INTEGER,
    status         TEXT NOT NULL DEFAULT 'draft'
                   CHECK (status IN ('draft', 'reviewed', 'published', 'archived')),
    content_hash   TEXT NOT NULL UNIQUE,
    group_id       TEXT,
    group_order    INTEGER,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_questions_status_difficulty
    ON questions (status, difficulty);

CREATE INDEX IF NOT EXISTS idx_questions_group
    ON questions (group_id, group_order);

CREATE TABLE IF NOT EXISTS question_groups (
    id            TEXT PRIMARY KEY,
    material      TEXT NOT NULL,
    material_hash TEXT NOT NULL UNIQUE,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS question_group_images (
    group_id          TEXT NOT NULL REFERENCES question_groups (id) ON DELETE CASCADE,
    position          INTEGER NOT NULL,
    role              TEXT NOT NULL,
    file_path         TEXT,
    asset_id          TEXT,
    caption           TEXT,
    spatial_meta_json TEXT,
    PRIMARY KEY (group_id, position)
);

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
    section_codes_json TEXT NOT NULL DEFAULT '[]',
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


# 升级前必须确认这些核心表的列还在，避免"版本号对但结构损坏"仍继续运行
REQUIRED_COLUMNS = {
    "questions": {"id", "content", "answer", "difficulty", "question_type", "status", "content_hash", "group_id"},
    "assets": {"id", "sha256", "stored_path", "media_type"},
    "practices": {"id", "created_at", "section_codes_json"},
    "assessments": {"id", "practice_id", "item_count"},
}


def create_pre_migration_backup(current: int) -> Path | None:
    """真正执行迁移之前，用 sqlite backup API 留一份可回滚的完整快照。"""
    if not db_path().is_file():
        return None
    backup_dir = settings.data_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"pre-migration-v{current}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    source = sqlite3.connect(f"file:{db_path()}?mode=ro", uri=True)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
        if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"迁移前快照完整性校验失败：{target}")
    finally:
        source.close()
        destination.close()
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    log.info("迁移前快照已保存：%s", target)
    return target


def validate_schema(connection: sqlite3.Connection) -> None:
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, required in REQUIRED_COLUMNS.items():
        if table not in tables:
            raise RuntimeError(f"数据库缺少必要表 {table}，请从备份恢复后再启动")
        actual = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        missing = required - actual
        if missing:
            raise RuntimeError(f"数据库表 {table} 缺少列 {sorted(missing)}，请从备份恢复后再启动")


def init_db() -> int:
    """建表并返回当前 schema 版本。

    BASE_SQL 全部是 `CREATE ... IF NOT EXISTS`，因此新增表天然幂等，老库启动即补齐；
    `MIGRATIONS` 只留给"改列/改约束/搬数据"这类真正需要按版本执行的动作。
    迁移前留快照；未来版本库拒绝启动；最终做结构校验后才写版本号。
    """
    with session() as connection:
        current = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"数据库版本 v{current} 高于程序支持的 v{SCHEMA_VERSION}；请升级程序，不要用旧程序覆盖新库"
            )
        existing_tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "questions" not in existing_tables:
            # 全新库：BASE_SQL 直接按最新结构建表，跳过 ALTER 型迁移。
            connection.executescript(BASE_SQL)
            validate_schema(connection)
            connection.execute(f"PRAGMA user_version={int(SCHEMA_VERSION)}")
            return SCHEMA_VERSION
        pending = [version for version in sorted(MIGRATIONS) if current < version <= SCHEMA_VERSION]
        if pending:
            create_pre_migration_backup(current)
            for version in pending:
                for statement in MIGRATIONS[version]:
                    connection.execute(statement)
                log.info("迁移到 schema v%s", version)
                current = version
        connection.executescript(BASE_SQL)
        validate_schema(connection)
        connection.execute(f"PRAGMA user_version={int(SCHEMA_VERSION)}")
        return SCHEMA_VERSION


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
