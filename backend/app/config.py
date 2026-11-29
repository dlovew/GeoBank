"""运行配置：全部来自环境变量，便于 Docker / NAS 部署。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_VERSION = "0.10.0"
CONTRACT_VERSION = "1.0.0"

APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent


def resolve_schema_path() -> Path:
    """定位 schemas/question.schema.json。

    支持两种目录布局：
      仓库开发：backend/app/main.py -> <repo>/schemas/question.schema.json
      容器运行：/app/app/main.py    -> /app/schemas/question.schema.json
    """
    override = os.environ.get("GEOBANK_SCHEMA_PATH", "").strip()
    if override:
        return Path(override).expanduser().resolve()

    candidates = (
        PROJECT_DIR / "schemas" / "question.schema.json",
        PROJECT_DIR.parent / "schemas" / "question.schema.json",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def resolve_project_file(*relative: str) -> Path:
    """在仓库布局（<repo>/...）与容器布局（/app/...）下定位随镜像分发的文件。"""
    override = os.environ.get("GEOBANK_PROJECT_DIR", "").strip()
    bases = (
        [Path(override).expanduser().resolve()]
        if override
        else [PROJECT_DIR, PROJECT_DIR.parent]
    )
    for base in bases:
        candidate = base.joinpath(*relative)
        if candidate.exists():
            return candidate
    return bases[0].joinpath(*relative)


def resolve_catalog_dir() -> Path:
    """定位 data/（含 curriculum 与 knowledge），与运行数据目录分离。"""
    override = os.environ.get("GEOBANK_CATALOG_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    for base in (PROJECT_DIR, PROJECT_DIR.parent):
        candidate = base / "data"
        if (candidate / "curriculum").is_dir():
            return candidate
    return PROJECT_DIR.parent / "data"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    asset_dir: Path
    catalog_dir: Path
    schema_path: Path
    static_dir: Path
    host: str
    port: int

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(os.environ.get("GEOBANK_DATA_DIR", "data")).expanduser().resolve()
        asset_dir = Path(
            os.environ.get("GEOBANK_ASSET_DIR", str(data_dir / "assets"))
        ).expanduser().resolve()
        return cls(
            data_dir=data_dir,
            asset_dir=asset_dir,
            catalog_dir=resolve_catalog_dir(),
            schema_path=resolve_schema_path(),
            static_dir=resolve_project_file("backend", "static"),
            host=os.environ.get("GEOBANK_HOST", "0.0.0.0"),
            port=int(os.environ.get("GEOBANK_PORT", "8000")),
        )


settings = Settings.from_env()
