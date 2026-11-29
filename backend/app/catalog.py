"""教材目录与知识点词表的只读索引（进程内加载一次）。

数据来源是仓库里的 data/ 目录（随镜像分发），与运行数据（SQLite/图片）分离。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from .config import settings

log = logging.getLogger("geobank.catalog")


@dataclass
class KnowledgeNode:
    code: str
    name: str
    path: list[str]
    level: int
    aliases: list[str]
    is_leaf: bool

    @property
    def path_text(self) -> str:
        return "/".join(self.path)


@dataclass
class Section:
    code: str
    name: str
    kind: str
    order: int
    page: int | None
    knowledge_codes: list[str]
    unit_code: str

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "kind": self.kind,
            "order": self.order,
            "page": self.page,
            "knowledge_codes": self.knowledge_codes,
            "unit_code": self.unit_code,
        }


@dataclass
class Unit:
    code: str
    name: str
    order: int
    knowledge_codes: list[str]
    sections: list[Section] = field(default_factory=list)


@dataclass
class Volume:
    code: str
    name: str
    stage: str
    order: int
    version_code: str
    version_name: str
    edition: str
    units: list[Unit] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.version_name} · {self.name}"


class Catalog:
    def __init__(self) -> None:
        self.nodes: dict[str, KnowledgeNode] = {}
        self.path_to_code: dict[str, str] = {}
        self.tree: list[dict] = []
        self.volumes: dict[str, Volume] = {}
        self.sections: dict[str, Section] = {}
        self.version_order: list[str] = []
        self.errors: list[str] = []

    # ---- 加载 ---------------------------------------------------------- #
    def load(self) -> None:
        self.nodes.clear()
        self.path_to_code.clear()
        self.volumes.clear()
        self.sections.clear()
        self.errors.clear()
        self._load_knowledge()
        self._load_curriculum()
        log.info(
            "目录已加载：%s 个知识点、%s 册教材、%s 个节",
            len(self.nodes),
            len(self.volumes),
            len(self.sections),
        )

    def _load_knowledge(self) -> None:
        directory = settings.catalog_dir / "knowledge"
        files = sorted(directory.glob("*.json")) if directory.is_dir() else []
        if not files:
            self.errors.append(f"没有找到知识点词表：{directory}")
            return

        def walk(nodes, trail):
            out = []
            for raw in nodes or []:
                path = [*trail, raw["name"]]
                code = raw["code"]
                children = raw.get("children") or []
                node = KnowledgeNode(
                    code=code,
                    name=raw["name"],
                    path=path,
                    level=int(raw.get("level", len(path))),
                    aliases=list(raw.get("aliases") or []),
                    is_leaf=not children,
                )
                self.nodes[code] = node
                self.path_to_code[node.path_text] = code
                out.append(
                    {
                        "code": code,
                        "name": raw["name"],
                        "level": node.level,
                        "leaf": node.is_leaf,
                        "aliases": node.aliases,
                        "children": walk(children, path),
                    }
                )
            return out

        try:
            tree = json.loads(files[0].read_text(encoding="utf-8"))
            self.tree = walk(tree.get("nodes"), [])
        except Exception as exc:  # noqa: BLE001
            self.errors.append(f"知识点词表加载失败：{type(exc).__name__}: {exc}")

    def _load_curriculum(self) -> None:
        directory = settings.catalog_dir / "curriculum"
        files = sorted(directory.glob("*/*.json")) if directory.is_dir() else []
        if not files:
            self.errors.append(f"没有找到教材目录：{directory}")
            return
        for path in files:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                self.errors.append(f"{path.name} 解析失败：{exc}")
                continue
            version = raw.get("version", {})
            volume_info = raw.get("volume", {})
            volume = Volume(
                code=volume_info.get("code", ""),
                name=volume_info.get("name", ""),
                stage=volume_info.get("stage", ""),
                order=int(volume_info.get("order", 0)),
                version_code=version.get("code", ""),
                version_name=version.get("name", ""),
                edition=str(version.get("edition", "")),
            )
            for unit_raw in raw.get("units", []):
                unit = Unit(
                    code=unit_raw.get("code", ""),
                    name=unit_raw.get("name", ""),
                    order=int(unit_raw.get("order", 0)),
                    knowledge_codes=list(unit_raw.get("knowledge_codes") or []),
                )
                for section_raw in unit_raw.get("sections", []):
                    section = Section(
                        code=section_raw.get("code", ""),
                        name=section_raw.get("name", ""),
                        kind=section_raw.get("kind", "section"),
                        order=int(section_raw.get("order", 0)),
                        page=section_raw.get("page"),
                        knowledge_codes=list(section_raw.get("knowledge_codes") or []),
                        unit_code=unit.code,
                    )
                    unit.sections.append(section)
                    self.sections[section.code] = section
                volume.units.append(unit)
            self.volumes[volume.code] = volume
            if volume.version_code not in self.version_order:
                self.version_order.append(volume.version_code)

    # ---- 查询 ---------------------------------------------------------- #
    def knowledge(self, code: str) -> KnowledgeNode | None:
        return self.nodes.get(code)

    def code_for_path(self, path: list[str]) -> str | None:
        return self.path_to_code.get("/".join(part.strip() for part in path))

    def versions(self) -> list[dict]:
        grouped: dict[str, dict] = {}
        for volume in self.volumes.values():
            entry = grouped.setdefault(
                volume.version_code,
                {"code": volume.version_code, "name": volume.version_name, "volumes": []},
            )
            entry["volumes"].append(
                {
                    "code": volume.code,
                    "name": volume.name,
                    "stage": volume.stage,
                    "order": volume.order,
                    "label": volume.label,
                    "units": len(volume.units),
                    "sections": sum(len(unit.sections) for unit in volume.units),
                }
            )
        result = []
        for code in self.version_order:
            entry = grouped.get(code)
            if entry:
                entry["volumes"].sort(key=lambda item: item["order"])
                result.append(entry)
        return result

    def volume(self, code: str) -> Volume | None:
        return self.volumes.get(code)

    def volume_detail(self, code: str) -> dict | None:
        volume = self.volumes.get(code)
        if volume is None:
            return None
        return {
            "code": volume.code,
            "name": volume.name,
            "label": volume.label,
            "version": {"code": volume.version_code, "name": volume.version_name},
            "units": [
                {
                    "code": unit.code,
                    "name": unit.name,
                    "order": unit.order,
                    "knowledge_codes": unit.knowledge_codes,
                    "sections": [section.to_dict() for section in unit.sections],
                }
                for unit in volume.units
            ],
        }

    def section(self, code: str) -> Section | None:
        return self.sections.get(code)

    def sections_for_codes(self, codes: list[str]) -> list[Section]:
        wanted = set(codes)
        return [
            section
            for section in self.sections.values()
            if wanted.intersection(section.knowledge_codes)
        ]

    # ---- 知识点关系 ---------------------------------------------------- #
    def tier(self, targets: set[str], code: str | None) -> int:
        """题目知识点与目标知识点的相关度：3 精确、2 更细、1 更粗、0 无关。"""
        if not code or not targets:
            return 0
        if code in targets:
            return 3
        for target in targets:
            if code.startswith(f"{target}."):
                return 2
            if target.startswith(f"{code}."):
                return 1
        return 0

    def target_codes(self, *, section_code: str | None, knowledge_codes: list[str]) -> tuple[set[str], dict]:
        """把"某节课"或"若干知识点"解析成目标知识点集合。"""
        details: dict = {"section": None, "knowledge": []}
        targets: set[str] = set()
        if section_code:
            section = self.section(section_code)
            if section is None:
                raise KeyError(f"未知的节 code：{section_code}")
            targets.update(section.knowledge_codes)
            details["section"] = section.to_dict()
            details["section"]["volume_code"] = self._volume_of_section(section.code)
        for code in knowledge_codes:
            node = self.nodes.get(code)
            if node is None:
                raise KeyError(f"未知的知识点 code：{code}")
            targets.add(code)
            details["knowledge"].append({"code": code, "name": node.name, "path": node.path_text})
        if not targets:
            raise ValueError("需要指定 section_code 或至少一个 knowledge_code")
        return targets, details

    def volume_of_section(self, section_code: str) -> str:
        return self._volume_of_section(section_code)

    def _volume_of_section(self, section_code: str) -> str:
        for volume in self.volumes.values():
            for unit in volume.units:
                for section in unit.sections:
                    if section.code == section_code:
                        return volume.code
        return ""


catalog = Catalog()
