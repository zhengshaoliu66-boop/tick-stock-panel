"""策略体检 API — GET /api/strategies/{id}/health 的聚合与降级行为。

沿用 mini-app 模式: 只挂 strategies 路由, 手工注入 strategy_engine,
不进主应用 lifespan。纯逻辑口径见 tests/test_strategy_health_report.py。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.strategy import router
from app.services.guardian_store import GuardianStore


class _Repo:
    def __init__(self, data_dir: Path) -> None:
        self.store = SimpleNamespace(data_dir=data_dir)


class _StrategyEngine:
    def get(self, strategy_id):
        if strategy_id == "ghost":
            raise ValueError(f"unknown strategy: {strategy_id}")
        if strategy_id == "lab_only":
            return SimpleNamespace(meta={"research_only": True, "name": "研究模板"})
        return SimpleNamespace(meta={"name": f"策略 {strategy_id}"})

    def list_strategies(self, *, include_research: bool = False):
        return [{"id": "s1", "name": "策略 s1"}, {"id": "s2", "name": "策略 s2"}]


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.repo = _Repo(tmp_path)
    app.state.strategy_engine = _StrategyEngine()
    return TestClient(app)


def _write_manifest(
    data_dir: Path,
    run_id: str,
    strategy_id: str,
    *,
    lookahead: str = "passed",
    mtime: float | None = None,
) -> None:
    root = data_dir / "backtest_runs"
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{run_id}.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "run_id": run_id,
                "created_at": "2026-07-01T00:00:00+00:00",
                "strategy": {"id": strategy_id},
                "lookahead": {"status": lookahead, "differences": 0},
                "execution_timing": {"status": "passed"},
                "result_summary": {
                    "total_return": 0.3,
                    "annual_return": 0.2,
                    "max_drawdown": -0.1,
                    "sharpe": 1.5,
                    "win_rate": 0.6,
                    "n_trades": 50,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def test_unknown_strategy_404(client: TestClient):
    assert client.get("/api/strategies/ghost/health").status_code == 404


def test_research_only_strategy_404(client: TestClient):
    assert client.get("/api/strategies/lab_only/health").status_code == 404


def test_no_artifacts_all_unknown(client: TestClient):
    resp = client.get("/api/strategies/s1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["strategy_id"] == "s1"
    assert body["overall"] == "unknown"
    assert body["baseline"] is None
    assert body["factor_attribution"] is None
    for dimension in body["dimensions"].values():
        assert dimension["status"] == "unknown"


def test_evidence_pass_with_baseline(client: TestClient, tmp_path: Path):
    _write_manifest(tmp_path, "a" * 16, "s1")
    body = client.get("/api/strategies/s1/health").json()
    assert body["dimensions"]["evidence"]["status"] == "pass"
    assert body["dimensions"]["evidence"]["run_id"] == "a" * 16
    assert body["baseline"]["sharpe"] == 1.5
    # 只做过数据核查、没有前瞻验证时总评仍是 unknown, 不凑成健康。
    assert body["overall"] == "unknown"


def test_evidence_failed_is_risky(client: TestClient, tmp_path: Path):
    _write_manifest(tmp_path, "a" * 16, "s1", lookahead="failed")
    body = client.get("/api/strategies/s1/health").json()
    assert body["dimensions"]["evidence"]["status"] == "fail"
    assert body["overall"] == "risky"


def test_evidence_plus_guardian_healthy(client: TestClient, tmp_path: Path):
    _write_manifest(tmp_path, "a" * 16, "s1")
    store = GuardianStore(tmp_path)
    store.create_baseline(
        "s1",
        kind="trailing_reference",
        data_as_of="2026-07-01",
        objective="sharpe",
        metrics={"score": 1.5, "n_trades": 50, "max_drawdown": -0.1},
    )
    store.set_status("s1", "healthy")
    body = client.get("/api/strategies/s1/health").json()
    assert body["dimensions"]["guardian"]["status"] == "pass"
    assert body["overall"] == "healthy"


def test_other_strategy_manifest_ignored(client: TestClient, tmp_path: Path):
    _write_manifest(tmp_path, "a" * 16, "s2")
    body = client.get("/api/strategies/s1/health").json()
    assert body["dimensions"]["evidence"]["status"] == "unknown"


def test_corrupt_manifest_skipped(client: TestClient, tmp_path: Path):
    _write_manifest(tmp_path, "a" * 16, "s1", mtime=1_000_000)
    corrupt = tmp_path / "backtest_runs" / f"{'b' * 16}.json"
    corrupt.write_text("{not json", encoding="utf-8")
    os.utime(corrupt, (2_000_000, 2_000_000))
    body = client.get("/api/strategies/s1/health").json()
    assert body["dimensions"]["evidence"]["status"] == "pass"
    assert body["dimensions"]["evidence"]["run_id"] == "a" * 16


def test_old_schema_version_ignored(client: TestClient, tmp_path: Path):
    _write_manifest(tmp_path, "a" * 16, "s1")
    path = tmp_path / "backtest_runs" / f"{'a' * 16}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema_version"] = 2
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    body = client.get("/api/strategies/s1/health").json()
    assert body["dimensions"]["evidence"]["status"] == "unknown"


def test_overview_empty(client: TestClient):
    resp = client.get("/api/strategies/health/overview")
    assert resp.status_code == 200
    assert resp.json() == {"items": [{"strategy_id": "s1", "overall": "unknown"},
                                     {"strategy_id": "s2", "overall": "unknown"}]}


def test_overview_aggregates_without_n_plus_one(client: TestClient, tmp_path: Path):
    _write_manifest(tmp_path, "a" * 16, "s1", mtime=1_000_000)
    _write_manifest(tmp_path, "b" * 16, "s1", lookahead="failed", mtime=2_000_000)
    store = GuardianStore(tmp_path)
    store.create_baseline(
        "s2",
        kind="trailing_reference",
        data_as_of="2026-07-01",
        objective="sharpe",
        metrics={"score": 1.0, "n_trades": 20, "max_drawdown": -0.1},
    )
    store.set_status("s2", "watch")
    body = client.get("/api/strategies/health/overview").json()
    overalls = {item["strategy_id"]: item["overall"] for item in body["items"]}
    # s1 取最新一条 (failed) 而非较早的 passed; s2 只有守护观察。
    assert overalls == {"s1": "risky", "s2": "watch"}


def test_overview_not_shadowed_by_strategy_id_route(client: TestClient):
    # /health/overview 不得被 /{strategy_id}/... 路由吞掉 (strategy_id="health")。
    resp = client.get("/api/strategies/health/overview")
    assert resp.status_code == 200
    assert "items" in resp.json()


def test_find_latest_runs_by_strategy(tmp_path: Path):
    from app.backtest.evidence import find_latest_runs_by_strategy

    _write_manifest(tmp_path, "a" * 16, "s1", mtime=1_000_000)
    _write_manifest(tmp_path, "b" * 16, "s2", mtime=2_000_000)
    _write_manifest(tmp_path, "c" * 16, "s1", mtime=3_000_000)
    corrupt = tmp_path / "backtest_runs" / f"{'d' * 16}.json"
    corrupt.write_text("{not json", encoding="utf-8")
    os.utime(corrupt, (4_000_000, 4_000_000))

    assert find_latest_runs_by_strategy(tmp_path) == {"s1": "c" * 16, "s2": "b" * 16}
    # 扫描上限截断: 损坏文件同样占窗口名额 (mtime 最新), 窗口只含损坏+c 时
    # s2 不可见; 窗口扩到 3 条才纳入 b。
    assert find_latest_runs_by_strategy(tmp_path, max_scan=3) == {"s1": "c" * 16, "s2": "b" * 16}
    assert find_latest_runs_by_strategy(tmp_path, max_scan=2) == {"s1": "c" * 16}
    assert find_latest_runs_by_strategy(tmp_path, max_scan=1) == {}


def test_health_includes_summary_sections(client: TestClient, tmp_path: Path):
    from app.services.health_store import update_section

    update_section(tmp_path, "s1", "robustness", {
        "objective": "sharpe", "best_score": 1.2,
        "convergence_label": "unanimous", "plateau_label": "peak",
    })
    update_section(tmp_path, "s1", "walkforward", {
        "objective": "sharpe", "n_folds": 4, "compounded_oos_return": 0.15,
        "degradation": 0.1, "consistency": 0.75,
    })
    update_section(tmp_path, "s1", "factor_attribution", {
        "factors": [{"factor": "mom_20d", "win_mean": 0.1, "lose_mean": -0.02,
                     "win_n": 30, "lose_n": 20}],
        "n_win": 30, "n_lose": 20,
    })
    body = client.get("/api/strategies/s1/health").json()
    assert body["dimensions"]["robustness"]["status"] == "warn"  # 孤峰
    assert body["dimensions"]["walkforward"]["status"] == "pass"
    assert body["factor_attribution"]["factors"][0]["factor"] == "mom_20d"
    # overview 同步反映 (robustness warn → overall watch)
    overview = client.get("/api/strategies/health/overview").json()
    overalls = {item["strategy_id"]: item["overall"] for item in overview["items"]}
    assert overalls["s1"] == "watch"


def test_health_paper_consistency_wired(client: TestClient, tmp_path: Path, monkeypatch):
    from app.api import strategy as strategy_api

    fills, orders = [], []
    for i in range(10):
        fills.append({"kind": "fill", "seq": i * 2 + 1, "order_id": f"b{i}",
                      "symbol": "600000.SH", "side": "buy", "qty": 100, "price": 10.0, "fee": 0.0})
        fills.append({"kind": "fill", "seq": i * 2 + 2, "order_id": f"s{i}",
                      "symbol": "600000.SH", "side": "sell", "qty": 100, "price": 11.0, "fee": 0.0})
        orders += [{"id": f"b{i}", "source": "auto:r1"}, {"id": f"s{i}", "source": "auto:r1"}]
    rules = [{"id": "r1", "match_kind": "strategy", "match_id": "s1"}]
    monkeypatch.setattr(strategy_api, "_load_paper_inputs", lambda data_dir: (fills, orders, rules))

    body = client.get("/api/strategies/s1/health").json()
    dimension = body["dimensions"]["paper_consistency"]
    assert dimension["status"] == "pass"  # 无回测基线可偏差 → 回合数达标即通过
    assert dimension["summary"]["n_rounds"] == 10

    # 其他策略没有匹配规则 → 未接入
    body2 = client.get("/api/strategies/s2/health").json()
    assert body2["dimensions"]["paper_consistency"]["status"] == "unknown"
    assert body2["dimensions"]["paper_consistency"]["summary"] is None
