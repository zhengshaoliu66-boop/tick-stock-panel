"""策略体检报告纯逻辑 — 聚合既有可信度产物, 不做任何 IO。

口径纪律 (与 mining 晋级 / guardian 判定同一 fail-closed 哲学):
- 缺数据一律 "unknown", 绝不静默凑成健康;
- 本模块只做索引、状态映射与总分级, 不重新计算任何统计
  (唯一例外是模拟盘回合: 由成交台账 FIFO 配对推导, 与 paper 域同口径);
- 各维度结论均可回到来源产物核对 (evidence run / guardian 档案 / 体检摘要)。

设计见 docs/strategy-health-report-plan.md。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from app.backtest.guardian import consecutive_watch

DIMENSION_STATUSES: frozenset[str] = frozenset({"pass", "warn", "fail", "unknown"})
OVERALL_STATUSES: frozenset[str] = frozenset({"healthy", "watch", "risky", "unknown"})

_EVIDENCE_STATUS_MAP = {
    "passed": "pass",
    "failed": "fail",
    "error": "fail",
    # 查了但没查完 (数据不足/部分完成/取消) 不算通过, 也不是策略的问题。
    "insufficient": "warn",
    "partial": "warn",
    "cancelled": "warn",
}

# 成交时点核对: insufficient 只表示零交易可比对, 是正常结果, 不参与降级。
_TIMING_STATUS_MAP = {"passed": "pass", "failed": "fail"}

_GUARDIAN_STATUS_MAP = {"healthy": "pass", "watch": "warn", "retired": "fail"}

_BASELINE_KEYS = (
    "total_return", "annual_return", "max_drawdown", "sharpe", "win_rate", "n_trades",
    "profit_factor",
)

# 滚动样本外: 归一空间 IS-OOS 退化超过该值视为过拟合信号 (与守护 watch 默认同量级)。
_DEGRADATION_WARN = 0.5
# 模拟盘一致性: 回合数不足时统计只是噪声, fail-closed 判 unknown。
_MIN_PAPER_ROUNDS = 10
_WIN_RATE_TOLERANCE = 0.15
_PROFIT_FACTOR_TOLERANCE = 0.5

_DISCLAIMER = "体检聚合既有结论，不构成无泄漏证明；请结合来源页核对。"

_SEVERITY = {"pass": 0, "warn": 1, "fail": 2}


def _worst(left: str, right: str) -> str:
    return right if _SEVERITY[right] > _SEVERITY[left] else left


# ── 摘要提取 (writer 侧纯函数: 运行结果 → 落盘摘要) ──────────────────


def robustness_summary_from_result(result: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """稳健参数筛选结果 → 体检摘要。取消或无冠军 (无有效参数组) 时不留摘要。"""
    if not isinstance(result, Mapping) or result.get("cancelled"):
        return None
    if result.get("best_params") is None:
        return None
    convergence = result.get("convergence")
    plateau = result.get("plateau")
    return {
        "objective": result.get("objective"),
        "best_score": result.get("best_score"),
        "k_segments": result.get("k_segments"),
        "n_combinations": result.get("n_combinations"),
        "convergence_label": convergence.get("label") if isinstance(convergence, Mapping) else None,
        "plateau_label": plateau.get("label") if isinstance(plateau, Mapping) else None,
    }


def walkforward_summary_from_result(result: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """滚动样本外结果 → 体检摘要。无有效折时不留摘要。"""
    if not isinstance(result, Mapping):
        return None
    summary = result.get("summary")
    if not isinstance(summary, Mapping) or not summary.get("n_folds"):
        return None
    return {
        "objective": result.get("objective"),
        "n_folds": summary.get("n_folds"),
        "n_skipped": result.get("n_skipped"),
        "compounded_oos_return": summary.get("compounded_oos_return"),
        "degradation": summary.get("degradation"),
        "consistency": summary.get("consistency"),
    }


# ── 模拟盘回合 (成交台账 FIFO 配对, 唯一的新计算) ─────────────────────


def paper_round_stats(
    fills: Sequence[Mapping[str, Any]],
    orders: Sequence[Mapping[str, Any]],
    rules: Sequence[Mapping[str, Any]],
    strategy_id: str,
) -> dict[str, Any] | None:
    """把成交台账按策略自动跟单规则归因, FIFO 配对成回合并统计。

    归因链: fill.order_id → order.source == "auto:{rule_id}" → rule.match_kind
    == "strategy" 且 match_id == strategy_id。手动单与其他策略的单据不计入。
    无匹配规则时返回 None (维度按"未接入"处理, 与"接了但零回合"区分)。

    pnl 口径: 卖出净额 (扣卖出费用) 减 消耗批次的买入成本 (含按比例摊的买入
    费用), 除以买入成本。卖出超出已归因买入的回合 (台账不完整) 跳过不计。
    """
    rule_ids = {
        str(rule.get("id"))
        for rule in rules
        if rule.get("match_kind") == "strategy" and rule.get("match_id") == strategy_id
    }
    if not rule_ids:
        return None
    auto_order_ids = {
        str(order.get("id"))
        for order in orders
        if str(order.get("source") or "").startswith("auto:")
        and str(order.get("source"))[5:] in rule_ids
    }
    mine = [
        fill for fill in fills
        if fill.get("kind") == "fill" and str(fill.get("order_id")) in auto_order_ids
    ]
    mine.sort(key=lambda fill: fill.get("seq") or 0)

    open_lots: dict[str, list[list[float]]] = {}
    pnls: list[float] = []
    for fill in mine:
        try:
            symbol = str(fill["symbol"])
            side = str(fill["side"])
            qty = float(fill["qty"])
            price = float(fill["price"])
            fee = float(fill.get("fee") or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if qty <= 0 or price <= 0:
            continue
        if side == "buy":
            open_lots.setdefault(symbol, []).append([qty, price, fee])
            continue
        if side != "sell":
            continue
        queue = open_lots.get(symbol)
        if not queue:
            continue  # 台账外建仓的卖出, 不猜成本
        remaining = qty
        basis = 0.0
        while remaining > 1e-9 and queue:
            lot = queue[0]
            take = min(remaining, lot[0])
            frac = take / lot[0]
            basis += take * lot[1] + lot[2] * frac
            lot[0] -= take
            lot[2] *= 1 - frac
            remaining -= take
            if lot[0] <= 1e-9:
                queue.pop(0)
        if basis <= 0 or remaining > 1e-9:
            continue
        proceeds = qty * price - fee
        pnls.append((proceeds - basis) / basis)

    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0
    profit_factor = (
        round(avg_win / avg_loss, 4) if avg_loss > 0 else None
    )  # 无亏损单时盈亏比无穷大, JSON 无法表达, 记 None 由展示层说明
    return {
        "n_rounds": len(pnls),
        "win_rate": round(len(wins) / len(pnls), 4) if pnls else None,
        "profit_factor": profit_factor,
        "avg_pnl": round(sum(pnls) / len(pnls), 4) if pnls else None,
    }


# ── 维度判定 ─────────────────────────────────────────────────────────


def _evidence_dimension(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(manifest, Mapping):
        return {"status": "unknown", "summary": None}
    lookahead = manifest.get("lookahead")
    timing = manifest.get("execution_timing")
    lookahead_status = lookahead.get("status") if isinstance(lookahead, Mapping) else None
    timing_status = timing.get("status") if isinstance(timing, Mapping) else None
    status = _EVIDENCE_STATUS_MAP.get(str(lookahead_status))
    mapped_timing = _TIMING_STATUS_MAP.get(str(timing_status))
    if status is None:
        # lookahead 缺失时成交时点核对失败仍应判 fail, 不能被缺字段吞掉。
        status = "fail" if mapped_timing == "fail" else "unknown"
    elif mapped_timing is not None:
        status = _worst(status, mapped_timing)
    return {
        "status": status,
        "summary": {
            "lookahead_status": lookahead_status,
            "differences": lookahead.get("differences") if isinstance(lookahead, Mapping) else None,
            "timing_status": timing_status,
        },
        "run_id": manifest.get("run_id"),
        "checked_at": manifest.get("created_at"),
    }


def _guardian_dimension(profile: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(profile, Mapping):
        return {"status": "unknown", "summary": None}
    raw_status = profile.get("status")
    # pending (入护未判定) 与非法状态一样按 unknown, 不猜结论。
    status = _GUARDIAN_STATUS_MAP.get(str(raw_status), "unknown")
    checks = profile.get("checks")
    checks = checks if isinstance(checks, list) else []
    last = checks[-1] if checks and isinstance(checks[-1], Mapping) else None
    return {
        "status": status,
        "summary": {
            "guardian_status": raw_status,
            "checks": len(checks),
            "consecutive_watch": consecutive_watch(checks),
            "last_check": {
                "checked_at": last.get("checked_at"),
                "verdict": last.get("verdict"),
                "degradation_pct": last.get("degradation_pct"),
            }
            if last
            else None,
        },
    }


def _section(health_summary: Mapping[str, Any] | None, name: str) -> Mapping[str, Any] | None:
    if not isinstance(health_summary, Mapping):
        return None
    sections = health_summary.get("sections")
    if not isinstance(sections, Mapping):
        return None
    value = sections.get(name)
    return value if isinstance(value, Mapping) else None


def _robustness_dimension(health_summary: Mapping[str, Any] | None) -> dict[str, Any]:
    section = _section(health_summary, "robustness")
    if section is None:
        return {"status": "unknown", "summary": None}
    convergence = section.get("convergence_label")
    plateau = section.get("plateau_label")
    if convergence == "no_data":
        status = "unknown"  # 各验证段均无冠军, 结论不可信
    elif plateau == "peak" or convergence == "scattered":
        # 孤峰 / 各段冠军不收敛: 过拟合警报 (robust-optimizer 设计口径)
        status = "warn"
    else:
        status = "pass"
    return {
        "status": status,
        "summary": {
            "objective": section.get("objective"),
            "best_score": section.get("best_score"),
            "convergence_label": convergence,
            "plateau_label": plateau,
            "recorded_at": section.get("recorded_at"),
        },
    }


def _walkforward_dimension(health_summary: Mapping[str, Any] | None) -> dict[str, Any]:
    section = _section(health_summary, "walkforward")
    if section is None:
        return {"status": "unknown", "summary": None}
    degradation = section.get("degradation")
    oos_return = section.get("compounded_oos_return")
    if not isinstance(degradation, (int, float)):
        status = "unknown"  # 退化无法计算时不猜
    else:
        degraded = degradation > _DEGRADATION_WARN
        negative = isinstance(oos_return, (int, float)) and oos_return < 0
        if degraded and negative:
            status = "fail"
        elif degraded or negative:
            status = "warn"
        else:
            status = "pass"
    return {
        "status": status,
        "summary": {
            "objective": section.get("objective"),
            "n_folds": section.get("n_folds"),
            "compounded_oos_return": oos_return,
            "degradation": degradation,
            "consistency": section.get("consistency"),
            "recorded_at": section.get("recorded_at"),
        },
    }


def _paper_dimension(
    stats: Mapping[str, Any] | None,
    baseline: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if stats is None:
        return {"status": "unknown", "summary": None}  # 无该策略的自动跟单规则
    n_rounds = stats.get("n_rounds") or 0
    summary = {**stats, "min_rounds": _MIN_PAPER_ROUNDS}
    if n_rounds < _MIN_PAPER_ROUNDS:
        return {"status": "unknown", "summary": summary}
    deviations: list[str] = []
    base_win_rate = (baseline or {}).get("win_rate")
    if (
        isinstance(base_win_rate, (int, float))
        and stats.get("win_rate") is not None
        and abs(stats["win_rate"] - base_win_rate) > _WIN_RATE_TOLERANCE
    ):
        deviations.append("win_rate")
    base_pf = (baseline or {}).get("profit_factor")
    if (
        isinstance(base_pf, (int, float))
        and stats.get("profit_factor") is not None
        and abs(stats["profit_factor"] - base_pf) > _PROFIT_FACTOR_TOLERANCE
    ):
        deviations.append("profit_factor")
    return {
        "status": "warn" if deviations else "pass",
        "summary": {**summary, "deviations": deviations},
    }


def _baseline(manifest: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(manifest, Mapping):
        return None
    summary = manifest.get("result_summary")
    if not isinstance(summary, Mapping):
        return None
    baseline = {key: summary.get(key) for key in _BASELINE_KEYS}
    return baseline if any(value is not None for value in baseline.values()) else None


def overall_status(dimensions: Mapping[str, Mapping[str, Any]]) -> str:
    """总分级: fail 优先, warn 次之; healthy 要求数据核查通过且至少一个
    前瞻性维度 (稳健性/样本外/守护) 通过; 其余一律 unknown。"""
    statuses = [dimension.get("status") for dimension in dimensions.values()]
    if "fail" in statuses:
        return "risky"
    if "warn" in statuses:
        return "watch"
    forward_pass = any(
        dimensions.get(name, {}).get("status") == "pass"
        for name in ("robustness", "walkforward", "guardian")
    )
    if dimensions.get("evidence", {}).get("status") == "pass" and forward_pass:
        return "healthy"
    return "unknown"


def build_health_report(
    *,
    strategy_id: str,
    evidence: Mapping[str, Any] | None,
    guardian_profile: Mapping[str, Any] | None,
    health_summary: Mapping[str, Any] | None = None,
    paper_fills: Sequence[Mapping[str, Any]] = (),
    paper_orders: Sequence[Mapping[str, Any]] = (),
    paper_rules: Sequence[Mapping[str, Any]] = (),
    generated_at: str | None = None,
) -> dict[str, Any]:
    baseline = _baseline(evidence)
    paper_stats = paper_round_stats(paper_fills, paper_orders, paper_rules, strategy_id)
    dimensions: dict[str, Any] = {
        "evidence": _evidence_dimension(evidence),
        "robustness": _robustness_dimension(health_summary),
        "walkforward": _walkforward_dimension(health_summary),
        "guardian": _guardian_dimension(guardian_profile),
        "paper_consistency": _paper_dimension(paper_stats, baseline),
    }
    attribution = _section(health_summary, "factor_attribution")
    return {
        "strategy_id": strategy_id,
        "generated_at": generated_at or datetime.now(UTC).isoformat(),
        "overall": overall_status(dimensions),
        "dimensions": dimensions,
        "baseline": baseline,
        "factor_attribution": dict(attribution) if attribution is not None else None,
        "disclaimer": _DISCLAIMER,
    }
