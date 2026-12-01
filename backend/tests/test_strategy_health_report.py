"""策略体检纯逻辑 — 状态映射、总分级与降级路径。"""
from __future__ import annotations

import pytest

from app.strategy.health_report import build_health_report, overall_status


def _manifest(**over):
    base = {
        "schema_version": 1,
        "run_id": "a" * 16,
        "created_at": "2026-07-01T00:00:00+00:00",
        "strategy": {"id": "s1"},
        "lookahead": {"status": "passed", "differences": 0},
        "execution_timing": {"status": "passed"},
        "result_summary": {
            "total_return": 0.3,
            "annual_return": 0.2,
            "max_drawdown": -0.1,
            "sharpe": 1.5,
            "win_rate": 0.6,
            "n_trades": 50,
            "profit_factor": 1.8,
        },
    }
    base.update(over)
    return base


def _profile(status="healthy", checks=None):
    return {"strategy_id": "s1", "status": status, "checks": checks if checks is not None else []}


def test_all_missing_is_unknown():
    report = build_health_report(strategy_id="s1", evidence=None, guardian_profile=None)
    assert report["overall"] == "unknown"
    assert report["baseline"] is None
    assert report["factor_attribution"] is None
    assert report["disclaimer"]
    for name in ("evidence", "guardian", "robustness", "walkforward", "paper_consistency"):
        assert report["dimensions"][name]["status"] == "unknown", name


@pytest.mark.parametrize(
    ("lookahead", "expected"),
    [
        ("passed", "pass"),
        ("failed", "fail"),
        ("error", "fail"),
        ("insufficient", "warn"),
        ("partial", "warn"),
        ("cancelled", "warn"),
        ("garbage", "unknown"),
    ],
)
def test_evidence_status_mapping(lookahead, expected):
    report = build_health_report(
        strategy_id="s1",
        evidence=_manifest(lookahead={"status": lookahead, "differences": 0}),
        guardian_profile=None,
    )
    dimension = report["dimensions"]["evidence"]
    assert dimension["status"] == expected
    assert dimension["run_id"] == "a" * 16
    assert dimension["checked_at"] == "2026-07-01T00:00:00+00:00"


def test_execution_timing_failed_fails_dimension():
    report = build_health_report(
        strategy_id="s1",
        evidence=_manifest(execution_timing={"status": "failed"}),
        guardian_profile=None,
    )
    assert report["dimensions"]["evidence"]["status"] == "fail"


def test_execution_timing_insufficient_is_neutral():
    # 零交易回测没有可比对成交, 是正常结果不是可信度问题。
    report = build_health_report(
        strategy_id="s1",
        evidence=_manifest(execution_timing={"status": "insufficient"}),
        guardian_profile=None,
    )
    assert report["dimensions"]["evidence"]["status"] == "pass"


def test_lookahead_missing_but_timing_failed_still_fails():
    report = build_health_report(
        strategy_id="s1",
        evidence=_manifest(lookahead=None, execution_timing={"status": "failed"}),
        guardian_profile=None,
    )
    assert report["dimensions"]["evidence"]["status"] == "fail"


@pytest.mark.parametrize(
    ("guardian_status", "expected"),
    [
        ("healthy", "pass"),
        ("watch", "warn"),
        ("retired", "fail"),
        ("pending", "unknown"),
        ("garbage", "unknown"),
    ],
)
def test_guardian_status_mapping(guardian_status, expected):
    report = build_health_report(
        strategy_id="s1", evidence=None, guardian_profile=_profile(status=guardian_status)
    )
    assert report["dimensions"]["guardian"]["status"] == expected


def test_guardian_consecutive_watch_surfaced():
    checks = [
        {"verdict": "healthy", "checked_at": "2026-06-01T00:00:00+00:00"},
        {"verdict": "watch", "checked_at": "2026-06-08T00:00:00+00:00", "degradation_pct": 0.25},
        {"verdict": "watch", "checked_at": "2026-06-15T00:00:00+00:00", "degradation_pct": 0.3},
    ]
    report = build_health_report(
        strategy_id="s1", evidence=None, guardian_profile=_profile(status="watch", checks=checks)
    )
    summary = report["dimensions"]["guardian"]["summary"]
    assert summary["checks"] == 3
    assert summary["consecutive_watch"] == 2
    assert summary["last_check"]["verdict"] == "watch"
    assert summary["last_check"]["degradation_pct"] == 0.3


def test_overall_fail_beats_warn():
    report = build_health_report(
        strategy_id="s1",
        evidence=_manifest(lookahead={"status": "failed", "differences": 3}),
        guardian_profile=_profile(status="watch"),
    )
    assert report["overall"] == "risky"


def test_overall_warn():
    report = build_health_report(
        strategy_id="s1",
        evidence=_manifest(lookahead={"status": "partial", "differences": 0}),
        guardian_profile=_profile(status="healthy"),
    )
    assert report["overall"] == "watch"


def test_overall_healthy_requires_evidence_pass():
    report = build_health_report(
        strategy_id="s1", evidence=None, guardian_profile=_profile(status="healthy")
    )
    assert report["overall"] == "unknown"


def test_overall_healthy():
    report = build_health_report(
        strategy_id="s1", evidence=_manifest(), guardian_profile=_profile(status="healthy")
    )
    assert report["overall"] == "healthy"


def test_baseline_extracted_from_result_summary():
    report = build_health_report(
        strategy_id="s1", evidence=_manifest(), guardian_profile=None
    )
    assert report["baseline"] == {
        "total_return": 0.3,
        "annual_return": 0.2,
        "max_drawdown": -0.1,
        "sharpe": 1.5,
        "win_rate": 0.6,
        "n_trades": 50,
        "profit_factor": 1.8,
    }


@pytest.mark.parametrize("summary", [None, {}, "not-a-dict"])
def test_baseline_missing_or_empty(summary):
    report = build_health_report(
        strategy_id="s1", evidence=_manifest(result_summary=summary), guardian_profile=None
    )
    assert report["baseline"] is None


def test_malformed_manifest_degrades_without_error():
    report = build_health_report(
        strategy_id="s1",
        evidence={"lookahead": "not-a-dict", "result_summary": 42},
        guardian_profile={"status": "healthy", "checks": "not-a-list"},
    )
    assert report["dimensions"]["evidence"]["status"] == "unknown"
    # 守护状态本身合法时不受 checks 形状影响, 但连续观察按 0 计。
    assert report["dimensions"]["guardian"]["status"] == "pass"
    assert report["dimensions"]["guardian"]["summary"]["consecutive_watch"] == 0


def test_overall_status_pure():
    assert (
        overall_status({"evidence": {"status": "pass"}, "guardian": {"status": "pass"}})
        == "healthy"
    )
    assert overall_status({"evidence": {"status": "pass"}}) == "unknown"
    assert overall_status({"guardian": {"status": "pass"}}) == "unknown"
    assert overall_status({}) == "unknown"


# ── P3: 稳健性 / 样本外 / 模拟盘一致性 / 因子归因 ─────────────────────


def _health_summary(**sections):
    return {"schema_version": 1, "strategy_id": "s1", "sections": sections}


def test_robustness_summary_extraction():
    from app.strategy.health_report import robustness_summary_from_result

    assert robustness_summary_from_result(None) is None
    assert robustness_summary_from_result({"cancelled": True, "best_params": {"n": 5}}) is None
    assert robustness_summary_from_result({"best_params": None}) is None
    summary = robustness_summary_from_result({
        "objective": "sharpe", "best_params": {"n": 5}, "best_score": 1.2,
        "k_segments": 4, "n_combinations": 36,
        "convergence": {"label": "unanimous"}, "plateau": {"label": "plateau"},
    })
    assert summary["convergence_label"] == "unanimous"
    assert summary["plateau_label"] == "plateau"


def test_walkforward_summary_extraction():
    from app.strategy.health_report import walkforward_summary_from_result

    assert walkforward_summary_from_result(None) is None
    assert walkforward_summary_from_result({"summary": {"n_folds": 0}}) is None
    summary = walkforward_summary_from_result({
        "objective": "sharpe", "n_skipped": 1,
        "summary": {"n_folds": 4, "compounded_oos_return": 0.12,
                    "degradation": 0.2, "consistency": 0.75},
    })
    assert summary["n_folds"] == 4
    assert summary["degradation"] == 0.2


@pytest.mark.parametrize(
    ("convergence", "plateau", "expected"),
    [
        ("unanimous", "plateau", "pass"),
        ("majority", "slope", "pass"),
        ("unanimous", "peak", "warn"),      # 孤峰 = 过拟合警报
        ("scattered", "plateau", "warn"),   # 各段冠军不收敛
        ("no_data", None, "unknown"),
    ],
)
def test_robustness_dimension(convergence, plateau, expected):
    report = build_health_report(
        strategy_id="s1", evidence=None, guardian_profile=None,
        health_summary=_health_summary(robustness={
            "objective": "sharpe", "best_score": 1.0,
            "convergence_label": convergence, "plateau_label": plateau,
        }),
    )
    assert report["dimensions"]["robustness"]["status"] == expected


@pytest.mark.parametrize(
    ("degradation", "oos_return", "expected"),
    [
        (0.1, 0.2, "pass"),
        (0.6, 0.2, "warn"),    # 退化超阈值
        (0.1, -0.05, "warn"),  # OOS 亏损但退化在阈值内
        (0.6, -0.05, "fail"),  # 又退化又亏损
        (None, 0.2, "unknown"),
    ],
)
def test_walkforward_dimension(degradation, oos_return, expected):
    report = build_health_report(
        strategy_id="s1", evidence=None, guardian_profile=None,
        health_summary=_health_summary(walkforward={
            "objective": "sharpe", "n_folds": 4,
            "compounded_oos_return": oos_return, "degradation": degradation,
        }),
    )
    assert report["dimensions"]["walkforward"]["status"] == expected


def _rule(rule_id="r1", strategy_id="s1"):
    return {"id": rule_id, "match_kind": "strategy", "match_id": strategy_id}


def _order(order_id, rule_id="r1"):
    return {"id": order_id, "source": f"auto:{rule_id}"}


def _fill(seq, order_id, symbol, side, qty, price, fee=0.0):
    return {"kind": "fill", "seq": seq, "order_id": order_id, "symbol": symbol,
            "side": side, "qty": qty, "price": price, "fee": fee}


def test_paper_round_stats_no_rules_is_none():
    from app.strategy.health_report import paper_round_stats

    assert paper_round_stats([], [], [], "s1") is None
    # 只有按 rule_id 匹配的非策略规则, 同样视为未接入
    assert paper_round_stats([], [], [{"id": "r1", "match_kind": "rule", "match_id": "x"}], "s1") is None


def test_paper_round_stats_fifo_with_fees():
    from app.strategy.health_report import paper_round_stats

    fills = [
        _fill(1, "o1", "600000.SH", "buy", 100, 10.0, fee=5.0),
        _fill(2, "o2", "600000.SH", "sell", 100, 11.0, fee=5.0),
    ]
    stats = paper_round_stats(fills, [_order("o1"), _order("o2")], [_rule()], "s1")
    assert stats["n_rounds"] == 1
    # basis = 100*10 + 5 = 1005; proceeds = 100*11 - 5 = 1095
    assert abs(stats["avg_pnl"] - (1095 - 1005) / 1005) < 1e-4  # avg_pnl 落 4 位小数
    assert stats["win_rate"] == 1.0
    assert stats["profit_factor"] is None  # 无亏损单 → 无穷大记 None


def test_paper_round_stats_fifo_partial_lots():
    from app.strategy.health_report import paper_round_stats

    fills = [
        _fill(1, "o1", "600000.SH", "buy", 100, 10.0),
        _fill(2, "o1", "600000.SH", "buy", 100, 12.0),
        _fill(3, "o2", "600000.SH", "sell", 150, 11.0),  # 消耗第一批全部 + 第二批一半
    ]
    stats = paper_round_stats(fills, [_order("o1"), _order("o2")], [_rule()], "s1")
    assert stats["n_rounds"] == 1
    # basis = 100*10 + 50*12 = 1600; proceeds = 150*11 = 1650
    assert abs(stats["avg_pnl"] - (1650 - 1600) / 1600) < 1e-4


def test_paper_round_stats_attribution_boundaries():
    from app.strategy.health_report import paper_round_stats

    fills = [
        _fill(1, "manual1", "600000.SH", "buy", 100, 10.0),   # 手动单不计
        _fill(2, "o1", "600000.SH", "sell", 100, 11.0),       # 无已归因买入 → 跳过
        _fill(3, "o9", "000001.SZ", "buy", 100, 10.0),        # 其他策略规则 → 不计
    ]
    orders = [
        {"id": "manual1", "source": "manual"},
        _order("o1"),
        _order("o9", rule_id="r_other"),
    ]
    rules = [_rule(), _rule("r_other", strategy_id="s2")]
    stats = paper_round_stats(fills, orders, rules, "s1")
    assert stats["n_rounds"] == 0
    assert stats["win_rate"] is None


def test_paper_dimension_min_rounds_fail_closed():
    fills, orders = [], []
    for i in range(4):  # 4 回合 < 10 门槛
        fills.append(_fill(i * 2 + 1, f"b{i}", "600000.SH", "buy", 100, 10.0))
        fills.append(_fill(i * 2 + 2, f"s{i}", "600000.SH", "sell", 100, 11.0))
        orders += [_order(f"b{i}"), _order(f"s{i}")]
    report = build_health_report(
        strategy_id="s1", evidence=_manifest(), guardian_profile=None,
        paper_fills=fills, paper_orders=orders, paper_rules=[_rule()],
    )
    dimension = report["dimensions"]["paper_consistency"]
    assert dimension["status"] == "unknown"
    assert dimension["summary"]["n_rounds"] == 4
    assert dimension["summary"]["min_rounds"] == 10


def test_paper_dimension_compares_with_baseline():
    fills, orders = [], []
    # 10 回合: 6 胜 4 负, 与基线 win_rate 0.6 / profit_factor 1.8 对齐
    for i in range(10):
        sell_price = 11.0 if i < 6 else 9.5
        fills.append(_fill(i * 2 + 1, f"b{i}", "600000.SH", "buy", 100, 10.0))
        fills.append(_fill(i * 2 + 2, f"s{i}", "600000.SH", "sell", 100, sell_price))
        orders += [_order(f"b{i}"), _order(f"s{i}")]
    report = build_health_report(
        strategy_id="s1", evidence=_manifest(), guardian_profile=None,
        paper_fills=fills, paper_orders=orders, paper_rules=[_rule()],
    )
    assert report["dimensions"]["paper_consistency"]["status"] == "pass"

    # 基线胜率 0.9 → 偏差 0.3 > 0.15 → warn
    skewed = _manifest(result_summary={**_manifest()["result_summary"], "win_rate": 0.9})
    report = build_health_report(
        strategy_id="s1", evidence=skewed, guardian_profile=None,
        paper_fills=fills, paper_orders=orders, paper_rules=[_rule()],
    )
    dimension = report["dimensions"]["paper_consistency"]
    assert dimension["status"] == "warn"
    assert "win_rate" in dimension["summary"]["deviations"]


def test_factor_attribution_from_health_summary():
    attribution = {"factors": [{"factor": "mom_20d", "win_mean": 0.1, "lose_mean": -0.02,
                                "win_n": 30, "lose_n": 20}], "n_win": 30, "n_lose": 20}
    report = build_health_report(
        strategy_id="s1", evidence=None, guardian_profile=None,
        health_summary=_health_summary(factor_attribution=attribution),
    )
    assert report["factor_attribution"]["factors"][0]["factor"] == "mom_20d"
