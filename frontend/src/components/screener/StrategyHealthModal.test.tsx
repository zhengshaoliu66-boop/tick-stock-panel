// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type StrategyHealthReport } from '@/lib/api'
import { StrategyHealthBadge } from './StrategyHealthBadge'
import { StrategyHealthModal } from './StrategyHealthModal'

vi.mock('@/lib/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api')>(),
  api: { strategyHealth: vi.fn() },
}))

const report: StrategyHealthReport = {
  strategy_id: 's1',
  generated_at: '2026-07-03T09:30:00+00:00',
  overall: 'healthy',
  dimensions: {
    evidence: {
      status: 'pass',
      summary: { lookahead_status: 'passed', differences: 0, timing_status: 'passed' },
      run_id: 'a'.repeat(16),
      checked_at: '2026-07-01T00:00:00+00:00',
    },
    robustness: {
      status: 'pass',
      summary: { objective: 'sharpe', best_score: 1.234, convergence_label: 'unanimous', plateau_label: 'plateau' },
    },
    walkforward: { status: 'unknown', summary: null },
    guardian: {
      status: 'pass',
      summary: { guardian_status: 'healthy', checks: 3, consecutive_watch: 0, last_check: null },
    },
    paper_consistency: { status: 'unknown', summary: { n_rounds: 4, min_rounds: 10 } },
  },
  baseline: {
    total_return: 0.3, annual_return: 0.2, max_drawdown: -0.1,
    sharpe: 1.5, win_rate: 0.6, n_trades: 50, profit_factor: 1.8,
  },
  factor_attribution: {
    factors: [{ factor: 'mom_20d', win_mean: 0.123, lose_mean: -0.02, win_n: 30, lose_n: 20 }],
    n_win: 30,
    n_lose: 20,
  },
  disclaimer: '体检聚合既有结论，不构成无泄漏证明；请结合来源页核对。',
}

let host: HTMLDivElement
let root: Root
let qc: QueryClient
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.mocked(api.strategyHealth).mockResolvedValue(report)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(async () => {
  await act(async () => root.unmount())
  qc.clear()
  host.remove()
  vi.clearAllMocks()
})

async function flush() { await act(async () => { await new Promise(r => setTimeout(r, 20)) }) }

async function renderModal() {
  await act(async () => root.render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <StrategyHealthModal strategyId="s1" strategyName="趋势突破" onClose={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  ))
  await flush()
}

it('badge renders status and fires click without bubbling to card', async () => {
  const onClick = vi.fn()
  const onCardClick = vi.fn()
  await act(async () => root.render(
    <div onClick={onCardClick}>
      <StrategyHealthBadge overall="risky" onClick={onClick} />
    </div>,
  ))
  const badge = host.querySelector('button[aria-label="策略体检: 风险"]') as HTMLButtonElement
  expect(badge).toBeTruthy()
  await act(async () => badge.click())
  expect(onClick).toHaveBeenCalledTimes(1)
  expect(onCardClick).not.toHaveBeenCalled()
})

it('modal renders dimensions, baseline and disclaimer from the report', async () => {
  await renderModal()
  const text = host.textContent ?? ''
  expect(vi.mocked(api.strategyHealth)).toHaveBeenCalledWith('s1')
  expect(text).toContain('策略体检 · 趋势突破')
  expect(text).toContain('健康')
  expect(text).toContain('数据核查')
  expect(text).toContain('抽样未发现差异')
  expect(text).toContain('策略守护')
  expect(text).toContain('复验 3 次')
  expect(text).toContain('各段冠军一致') // robustness 摘要行
  expect(text).toContain('稳健分 1.23')
  expect(text).toContain('尚未跑过滚动样本外检验') // walkforward 摘要为 null 时的占位
  expect(text).toContain('回合 4/10') // 模拟盘样本不足提示
  expect(text).toContain('夏普')
  expect(text).toContain('1.50')
  expect(text).toContain('盈亏比')
  expect(text).toContain('1.80')
  expect(text).toContain('60.0%')
  expect(text).toContain('因子归因')
  expect(text).toContain('mom_20d')
  expect(text).toContain('+0.143') // 胜单均值 - 败单均值
  expect(text).toContain('不构成无泄漏证明')
})

it('modal deep links point at the source pages', async () => {
  await renderModal()
  const hrefs = [...host.querySelectorAll('a')].map(a => a.getAttribute('href'))
  expect(hrefs).toContain('/backtest?tab=strategy')
  expect(hrefs).toContain('/backtest?tab=robustness')
  expect(hrefs).toContain('/paper')
})

it('modal shows error state with retry when the request fails', async () => {
  vi.mocked(api.strategyHealth).mockRejectedValue(new Error('boom'))
  await renderModal()
  expect(host.textContent).toContain('体检报告加载失败')
  expect(host.textContent).toContain('重试')
})
