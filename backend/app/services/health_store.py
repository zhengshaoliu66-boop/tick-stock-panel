"""策略体检摘要存储 — 稳健性/样本外/因子归因结论的最小持久化。

设计见 docs/strategy-health-report-plan.md §4.1。纪律:
- 各 section 独立读改写, 只存体检需要的摘要, 不存全量回放;
- 校验失败不落盘; 失败/取消的运行由调用方保证不写入, 已有摘要不被覆盖;
- 文件是用户数据, 损坏/缺失时读取方按 None 降级 (体检维度显示 unknown)。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.services.fs_utils import atomic_write_text

logger = logging.getLogger(__name__)

_SCHEMA_VERSION = 1
SECTIONS: frozenset[str] = frozenset({"robustness", "walkforward", "factor_attribution"})
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
# 摘要上限: 因子归因随因子数线性增长, 64KB 足够覆盖且能拦住误传全量结果。
_MAX_SECTION_BYTES = 64 * 1024

_LOCK = threading.RLock()


def _path(data_dir: Path | str, strategy_id: str) -> Path:
    if not isinstance(strategy_id, str) or not _SAFE_ID.fullmatch(strategy_id):
        raise ValueError("strategy_id contains unsafe characters for health summaries")
    root = (Path(data_dir) / "strategy_health").resolve()
    candidate = (root / f"{strategy_id}.json").resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("health summary path escapes root")
    return candidate


def load_summary(data_dir: Path | str, strategy_id: str) -> dict[str, Any] | None:
    """读取体检摘要; 缺失/损坏/旧 schema 一律 None (调用方按 unknown 降级)。"""
    try:
        path = _path(data_dir, strategy_id)
    except ValueError:
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != _SCHEMA_VERSION
        or value.get("strategy_id") != strategy_id
        or not isinstance(value.get("sections"), dict)
    ):
        return None
    return value


def update_section(
    data_dir: Path | str,
    strategy_id: str,
    section: str,
    payload: Mapping[str, Any],
) -> None:
    """读改写单个 section; 其他 section 保留。校验失败抛 ValueError 不落盘。"""
    if section not in SECTIONS:
        raise ValueError(f"unsupported health summary section: {section!r}")
    if not isinstance(payload, Mapping) or not payload:
        raise ValueError("health summary payload must be a non-empty mapping")
    entry = {"recorded_at": datetime.now(UTC).isoformat(), **dict(payload)}
    encoded = json.dumps(entry, ensure_ascii=False, allow_nan=False, default=str)
    if len(encoded.encode()) > _MAX_SECTION_BYTES:
        raise ValueError("health summary section exceeds size limit")
    with _LOCK:
        existing = load_summary(data_dir, strategy_id) or {
            "schema_version": _SCHEMA_VERSION,
            "strategy_id": strategy_id,
            "sections": {},
        }
        existing["sections"][section] = json.loads(encoded)
        path = _path(data_dir, strategy_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            path, json.dumps(existing, ensure_ascii=False, allow_nan=False, default=str)
        )
