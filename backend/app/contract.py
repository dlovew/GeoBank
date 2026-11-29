"""把 skill 的校验器（skill/validate.py）当契约模块复用。

后端与本地 skill 必须用同一份 schema、同一套语义规则、同一个 content_hash，
否则会出现"本地校验通过、服务端拒收"。
"""

from __future__ import annotations

import importlib.util
import sys
from functools import lru_cache

from .config import resolve_project_file


class ContractModuleError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def contract_module():
    path = resolve_project_file("skill", "validate.py")
    if not path.is_file():
        raise ContractModuleError(f"找不到契约校验器：{path}")
    spec = importlib.util.spec_from_file_location("geobank_validate", path)
    if spec is None or spec.loader is None:
        raise ContractModuleError(f"无法加载契约校验器：{path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("geobank_validate", module)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=2)
def validator(mode: str = "import"):
    module = contract_module()
    document = module.load_schema(module.DEFAULT_SCHEMA_PATH)[0]
    return module.build_validator(document, mode)


def content_hash(record: dict) -> str:
    return contract_module().content_hash(record)


def structural_errors(record: dict, mode: str = "import") -> list[str]:
    errors = []
    for error in validator(mode).iter_errors(record):
        pointer = "/" + "/".join(str(part) for part in error.absolute_path)
        errors.append(f"{pointer} {error.message}")
    return errors


def semantic_issues(record: dict) -> tuple[list[str], list[str]]:
    module = contract_module()
    errors, warnings = module.check_semantics(record, "import", None, False, None)
    return (
        [f"{pointer} {message}" for pointer, message in errors],
        [f"{pointer} {message}" for pointer, message in warnings],
    )
