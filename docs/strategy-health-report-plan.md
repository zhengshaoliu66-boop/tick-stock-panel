# 策略体检报告设计方案

> 状态: P1/P2/P3 已实现。后端 `GET /api/strategies/{id}/health` + `GET /api/strategies/health/overview`（批量徽标，单次扫描不 N+1）；前端策略卡片体检徽标 + 体检弹窗（复用既有 Modal 组件）。六维度全部接入：evidence / 稳健性 / 样本外 / 守护 / 模拟盘一致性 / 回测基线 + 因子归因块。
>
> P3 落地口径（与 §4 设计的差异）:
> - 摘要落盘在 `data/strategy_health/<strategy_id>.json`（`app/services/health_store.py`，与 guardian_store 同层）；稳健/样本外在各自 stream 任务成功且结果未被"日K数据已修正"作废后写入；因子归因在 `run_with_evidence` 保存 evidence 后写入（即每次正式回测刷新为最近一次）。
> - evidence manifest 的 `result_summary` 增加 `profit_factor`（`_scalar` 已把 inf 归一为 null）；旧 manifest 无此键 → 基线盈亏比显示 "—"，模拟盘一致性只比胜率。
> - 模拟盘一致性: 归因链 fill.order_id → order.source `auto:{rule_id}` → rule(match_kind=strategy, match_id)；FIFO 回合在 `health_report.paper_round_stats` 纯函数内推导（含费用摊分；台账外建仓/不完整回合跳过不计）；无亏损单时盈亏比为无穷大，JSON 记 null。
> 遵循 [CONTRIBUTING.md](../CONTRIBUTING.md) 的数据口径、插件化与测试矩阵要求。
> 背景: 可信度能力（evidence 未来数据检查、稳健参数筛选、滚动样本外、因子归因、策略守护、模拟盘）已分散在各页面，用户无法一眼回答"这个策略可信吗"。本功能把它们按 `strategy_id` 聚合成一页体检报告。

## 1. 目标与非目标

**目标**

- 按策略聚合现有可信度产物为一个 `HealthReport`，六个维度各自给出 `pass / warn / fail / unknown` 分级，外加一个总分级。
- 每个维度可展开看到依据摘要，并能深链到来源页面继续核对（与 AI 助手"工具足迹可核对"同一理念）。
- 全量只读聚合：不改动任何现有管线、不重新计算指标、不写入用户策略。

**非目标**

- 不新增任何统计口径或评分公式——所有维度复用现有产物的结论，本功能只做索引、映射与分级。
- 不提供"无未来函数证明"（evidence 文档已声明其边界），报告页需显式注明。
- 不自动修改策略参数、不自动退役策略（退役建议仍走 guardian 的人工确认路径）。
- V1 不做跨策略排行榜/打分排序；不做 OpenAPI 开放（先内部页面用，开放等契约稳定）。

## 2. 体检维度与数据来源

| 维度 | 数据来源（现有） | 状态映射 |
| :--- | :--- | :--- |
| **数据核查** | `data/backtest_runs/<run_id>.json`（`schema_version=1`，内含 strategy 描述与 evidence），按 `strategy_id` 取最近 run（`app/backtest/evidence.py`） | `pass`=抽样未发现差异；`fail`=检测到变化 / 检查错误；`warn`=数据不足 / 部分未完成 / 取消；`unknown`=从未核查 |
| **稳健性** | 稳健参数筛选最近一次的冠军结论（**需新增持久化**，见 §4.1） | `pass`=冠军收敛且有高原；`warn`=孤峰（过拟合警报）或退化率超参考线；`unknown`=未跑过 |
| **样本外** | 滚动样本外最近一次 OOS 拼接结果（**需新增持久化**，见 §4.1） | `pass`=OOS 复合净值为正且 IS→OOS 退化在阈值内；`warn`=退化超阈值；`fail`=OOS 为负且退化超阈值；`unknown`=未跑过 |
| **守护** | `GuardianStore` profile（`app/services/guardian_store.py`），status + `consecutive_watch` | `pass`=healthy；`warn`=watch（含连续观察告警）；`fail`=retired；`unknown`=未入护 |
| **模拟盘一致性** | `paper_auto` 规则（`match_id == strategy_id`）+ 成交台账推导的回合统计（`app/strategy/paper.py`），与回测基线对比 | `pass`=实际胜率/盈亏比与回测基线的偏差在带内；`warn`=偏差超带；`unknown`=回合数不足门槛（fail-closed，见 §3.3） |
| **回测基线** | 同 evidence run 的核心统计（夏普 / 最大回撤 / 胜率 / 盈亏比 / 交易数）+ 因子归因摘要（`meta.scoring` 非空时） | 仅展示，不参与分级（基线本身不是可信度信号） |

## 3. 聚合模型与分级规则

### 3.1 数据形状

```jsonc
{
  "strategy_id": "ma_golden_cross",
  "generated_at": "2026-07-03T09:30:00+08:00",
  "overall": "watch",              // healthy | watch | risky | unknown
  "dimensions": {
    "evidence":    { "status": "pass", "summary": {...}, "run_id": "...", "checked_at": "..." },
    "robustness":  { "status": "unknown", "summary": null },
    "walkforward": { "status": "warn", "summary": {"oos_return": 0.11, "is_oos_degradation": 0.42} },
    "guardian":    { "status": "pass", "summary": {"checks": 6, "consecutive_watch": 0} },
    "paper_consistency": { "status": "unknown", "summary": {"rounds": 4, "min_rounds": 10} }
  },
  "baseline": { "sharpe": 1.8, "max_drawdown": -0.12, "win_rate": 0.57, "pl_ratio": 1.6, "n_trades": 88 },
  "factor_attribution": null,       // 或 { "factors": [...] }，零额外计算
  "disclaimer": "体检聚合既有结论，不构成无泄漏证明；请结合来源页核对。"
}
```

### 3.2 总分级规则（纯函数）

- 任一维度 `fail` → `risky`
- 无 fail 但任一 `warn` → `watch`
- 至少 evidence + 一个前瞻性维度（稳健性/样本外/守护之一）为 `pass`，其余非 fail → `healthy`
- 其余（如只跑过一次回测、什么都没验过）→ `unknown`

`unknown` 是显式状态，绝不因"缺数据"而静默凑成 healthy（fail-closed，与 mining 的晋级门槛同一纪律）。

### 3.3 模拟盘一致性口径

- 回合统计由成交台账 FIFO 配对推导（与 paper 域 `replay_positions` 同口径），**不新造计算**。
- 与回测基线比较前设最小回合数门槛（初值 10），不足一律 `unknown`；偏差带初值：胜率差 ≤ 15 个百分点且盈亏比差 ≤ 0.5 → `pass`。
- 多账户 V1 只聚合 `default` 账户（API 接受 `?account=` 透传，UI 固定 default）。

### 3.4 模块分层（镜像 guardian）

- `app/strategy/health_report.py`：纯函数，无 IO——输入各 store 的原始 dict，输出 `HealthReport`；分级规则、evidence 状态映射、最小样本门槛全部在此，可单测。
- `app/api/strategies.py`（或新建 `app/api/health.py`）：HTTP 薄壳，读各 store、调纯函数、返回 JSON；不写锁（只读）。

## 4. 后端改动

### 4.1 唯一的写路径：稳健/OOS 结果摘要持久化

稳健筛选（`/api/backtest/robust/stream`）与滚动样本外（`/api/backtest/walkforward/stream`）目前结果只走 SSE、不落盘，聚合无米下锅。新增最小持久化：

- 两个 stream 的 `done` 事件处理处，把结果摘要写入 `data/strategy_health/<strategy_id>.json`（单文件原子写，镜像 `lots.py`/`paper.py` 的 `_write_lock` 与「全部校验通过才落盘」）。
- 只存体检需要的摘要（冠军参数指纹、收敛度/高原判据、OOS 净值头尾与复合收益、IS→OOS 退化、各折最优值漂移），不存全量回放。
- 失败/取消不覆盖已有摘要（保留上一次可用结论）。

### 4.2 新端点

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| GET | `/api/strategies/{strategy_id}/health` | 单个策略体检报告 |
| GET | `/api/strategies/health/overview` | 全策略 `(id, overall)` 列表，供策略页批量徽标（一次请求，不 N+1） |

不注册进 OpenAPI tier 视图（V1 内部用）。

## 5. 前端改动

- **徽标**：Screener 策略卡片与策略池行加体检四色徽标（healthy 绿 / watch 黄 / risky 红 / unknown 灰），数据来自 `health/overview` 查询（`QK` 惯例 + react-query，失效策略与 `guardianOverview` 同一模式）。
- **抽屉**：点击徽标打开体检抽屉，六个维度各一行（状态点 + 一句话依据 + 「去来源页」深链）：
  - 数据核查 → 回测页该 run 的 evidence 展开
  - 稳健性 / 样本外 → 回测页「验证」tab
  - 守护 → 回测页守护区（`StrategyGuardian.tsx`）
  - 模拟盘一致性 → 模拟盘扩展页对应账户
  - 回测基线与因子归因 → 回测结果区
- 抽屉底部固定展示 disclaimer 文案（§3.1）。
- 复用现有组件惯例（`AlertToast`、状态点样式参照守护区），不引入新组件库。

## 6. 分期

| 期 | 内容 | 出口标准 |
| :--- | :--- | :--- |
| P1 ✅ | `health_report.py` 纯函数 + 单测；`GET /strategies/{id}/health`（evidence、守护、基线三维度；归因无落盘产物，移至 P3） | pytest 绿，API 手工 curl 返回符合 §3.1 形状 |
| P2 ✅ | 徽标 + 体检弹窗（复用 Modal 组件；三维度版），深链接通；`GET /strategies/health/overview` 批量总评 | 前端测试绿，`pnpm build` 通过 |
| P3 ✅ | §4.1 摘要持久化接线；接入稳健性、样本外、模拟盘一致性、因子归因四维度 | 跑完一次稳健筛选/滚动OOS 后报告对应维度变化 |
| P4（可选） | 跨策略总览排序、盘前简报引用、OpenAPI 开放评审 | 另行立项 |

## 7. 测试矩阵

| 层 | 内容 |
| :--- | :--- |
| 后端纯函数（`tests/strategy/test_health_report.py`） | 总分级四态边界（含全 unknown、fail 吞掉 warn）；evidence 六态映射；最小回合门槛 fail-closed；bad JSON / 旧 `schema_version` / 缺字段时该维度降级 `unknown` 而不抛错 |
| API（`tests/api/test_strategies_health.py`） | 空数据 200 全 unknown；strategy 不存在 404；overview 不 N+1（单请求） |
| 持久化（P3） | 原子写、校验失败不落盘、失败不覆盖旧摘要 |
| 前端（`HealthBadge.test.tsx` / 抽屉测试） | 四态渲染、深链 href、disclaimer 存在 |

全量回归：`uv run pytest -q`（后端）+ `pnpm test`（前端），遵循 CONTRIBUTING 的合并标准。

## 8. 开放问题（评审需拍板）

1. 稳健/OOS 摘要落点：`data/strategy_health/` 独立目录（本文档倾向，职责单一） vs 挂进回测候选 provenance（少一个目录，但耦合候选生命周期）。
2. 模拟盘一致性的偏差带初值（15pp / 0.5）与最小回合数（10）是否作为可调阈值进设置页，还是常量先跑。
3. 复合策略（composite/overlay）的体检口径：V1 只对叶子策略出报告，复合策略徽标取"最差子策略"还是隐藏，需定夺。
