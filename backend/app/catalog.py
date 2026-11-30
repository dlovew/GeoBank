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

    def section_matches(self, codes: list[str], limit: int = 200) -> dict:
        """题目知识点 → 可能抽到它的教材节（按相关度 3 精确 / 2 更细 / 1 更粗 排序）。

        题目本身不存节标签，按节出题是用节的 knowledge_codes 与题目知识点做匹配，
        这里把同一套匹配结果提前算出来，供题库详情展示。
        """
        wanted = [code for code in codes if code]
        results: list[dict] = []
        if not wanted:
            return {"total": 0, "items": [], "truncated": False}
        for section in self.sections.values():
            targets = set(section.knowledge_codes)
            best = max((self.tier(targets, code) for code in wanted), default=0)
            if not best:
                continue
            volume_code = self._volume_of_section(section.code)
            volume = self.volume(volume_code)
            unit = None
            if volume is not None:
                unit = next((item for item in volume.units if item.code == section.unit_code), None)
            results.append(
                {
                    "code": section.code,
                    "name": section.name,
                    "kind": section.kind,
                    "tier": best,
                    "unit_code": section.unit_code,
                    "unit_name": unit.name if unit else "",
                    "volume_code": volume_code,
                    "volume_label": volume.label if volume else "",
                    "volume_order": volume.order if volume else 0,
                    "unit_order": unit.order if unit else 0,
                    "section_order": section.order,
                }
            )
        results.sort(
            key=lambda item: (
                -item["tier"],
                item["volume_order"],
                item["unit_order"],
                item["section_order"],
            )
        )
        return {
            "total": len(results),
            "items": results[:limit],
            "truncated": len(results) > limit,
        }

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

    def target_codes(
        self,
        *,
        section_code: str | None,
        section_codes: list[str] | None = None,
        knowledge_codes: list[str],
    ) -> tuple[set[str], dict]:
        """把"若干教材节"或"若干知识点"解析成目标知识点集合。"""
        details: dict = {"section": None, "sections": [], "knowledge": []}
        targets: set[str] = set()
        wanted_sections = [code for code in [section_code, *(section_codes or [])] if code]
        seen_sections: set[str] = set()
        for code in wanted_sections:
            if code in seen_sections:
                continue
            seen_sections.add(code)
            section = self.section(code)
            if section is None:
                raise KeyError(f"未知的节 code：{code}")
            targets.update(section.knowledge_codes)
            info = section.to_dict()
            info["volume_code"] = self._volume_of_section(section.code)
            details["sections"].append(info)
        if details["sections"]:
            details["section"] = details["sections"][0]
        for code in knowledge_codes:
            node = self.nodes.get(code)
            if node is None:
                raise KeyError(f"未知的知识点 code：{code}")
            targets.add(code)
            details["knowledge"].append({"code": code, "name": node.name, "path": node.path_text})
        if not targets:
            raise ValueError("需要指定 section_code / section_codes 或至少一个 knowledge_code")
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
