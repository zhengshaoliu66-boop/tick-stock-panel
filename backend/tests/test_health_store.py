"""体检摘要存储 — 读改写、降级与校验失败不落盘。"""
from __future__ import annotations

import json

import pytest

from app.services.health_store import load_summary, update_section


def test_roundtrip_and_sections_preserved(tmp_path):
    update_section(tmp_path, "s1", "robustness", {"objective": "sharpe", "best_score": 1.2})
    update_section(tmp_path, "s1", "walkforward", {"n_folds": 4, "degradation": 0.1})
    summary = load_summary(tmp_path, "s1")
    assert summary["strategy_id"] == "s1"
    assert summary["sections"]["robustness"]["best_score"] == 1.2
    assert summary["sections"]["robustness"]["recorded_at"]
    assert summary["sections"]["walkforward"]["n_folds"] == 4


def test_update_overwrites_only_target_section(tmp_path):
    update_section(tmp_path, "s1", "robustness", {"best_score": 1.0})
    update_section(tmp_path, "s1", "robustness", {"best_score": 2.0})
    update_section(tmp_path, "s1", "factor_attribution", {"factors": [], "n_win": 1, "n_lose": 1})
    summary = load_summary(tmp_path, "s1")
    assert summary["sections"]["robustness"]["best_score"] == 2.0
    assert "factor_attribution" in summary["sections"]


def test_load_missing_or_corrupt_returns_none(tmp_path):
    assert load_summary(tmp_path, "s1") is None
    path = tmp_path / "strategy_health" / "s1.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert load_summary(tmp_path, "s1") is None
    path.write_text(json.dumps({"schema_version": 99, "strategy_id": "s1", "sections": {}}))
    assert load_summary(tmp_path, "s1") is None
    path.write_text(json.dumps({"schema_version": 1, "strategy_id": "other", "sections": {}}))
    assert load_summary(tmp_path, "s1") is None


def test_invalid_input_rejected_without_writing(tmp_path):
    with pytest.raises(ValueError):
        update_section(tmp_path, "s1", "unknown_section", {"a": 1})
    with pytest.raises(ValueError):
        update_section(tmp_path, "s1", "robustness", {})
    with pytest.raises(ValueError):
        update_section(tmp_path, "s1", "robustness", {"blob": "x" * 70_000})
    with pytest.raises(ValueError):
        update_section(tmp_path, "../escape", "robustness", {"a": 1})
    assert load_summary(tmp_path, "s1") is None
    assert load_summary(tmp_path, "../escape") is None
    assert not (tmp_path / "strategy_health").exists() or not list(
        (tmp_path / "strategy_health").glob("*.json")
    )
