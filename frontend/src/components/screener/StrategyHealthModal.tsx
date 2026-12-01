import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api, type StrategyHealthDimension, type StrategyHealthReport } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { Modal } from '@/components/Modal'
import { ErrorState } from '@/components/ErrorState'
import { HEALTH_OVERALL_META, HEALTH_STATUS_META } from './StrategyHealthBadge'

// ===== 维度展示口径 =====

const DIMENSION_META: Record<string, { label: string; to: string; linkLabel: string }> = {
  evidence: { label: '数据核查', to: '/backtest?tab=strategy', linkLabel: '回测页查看证据' },
  robustness: { label: '稳健性', to: '/backtest?tab=robustness', linkLabel: '稳健参数筛选' },
  walkforward: { label: '样本外', to: '/backtest?tab=robustness', linkLabel: '滚动样本外检验' },
  guardian: { label: '策略守护', to: '/backtest?tab=robustness', linkLabel: '守护面板' },
  paper_consistency: { label: '模拟盘一致性', to: '/paper', linkLabel: '模拟盘' },
}
const DIMENSION_ORDER = ['evidence', 'robustness', 'walkforward', 'guardian', 'paper_consistency'] as const

const LOOKAHEAD_LABEL: Record<string, string> = {
  passed: '抽样未发现差异',
  failed: '检测到未来数据变化',
  error: '检查错误',
  insufficient: '数据不足',
  partial: '部分未完成',
  cancelled: '已取消',
}
const TIMING_LABEL: Record<string, string> = { passed: '通过', failed: '未通过', insufficient: '无成交可比对' }
const GUARDIAN_LABEL: Record<string, string> = { healthy: '健康', watch: '观察', retired: '已退役', pending: '待判定' }

function evidenceLine(dimension: StrategyHealthDimension): string {
  const s = dimension.summary
  if (!s) return '尚未做过回测数据核查'
  const parts = [LOOKAHEAD_LABEL[String(s.lookahead_status)] ?? '未核查']
  if (typeof s.differences === 'number' && s.differences > 0) parts.push(`差异 ${s.differences} 处`)
  if (s.timing_status) parts.push(`成交时点${TIMING_LABEL[String(s.timing_status)] ?? String(s.timing_status)}`)
  return parts.join(' · ')
}

function guardianLine(dimension: StrategyHealthDimension): string {
  const s = dimension.summary
  if (!s) return '未加入守护'
  const parts = [GUARDIAN_LABEL[String(s.guardian_status)] ?? String(s.guardian_status)]
  if (typeof s.checks === 'number') parts.push(`复验 ${s.checks} 次`)
  if (typeof s.consecutive_watch === 'number' && s.consecutive_watch > 0) {
    parts.push(`连续观察 ${s.consecutive_watch} 次`)
  }
  return parts.join(' · ')
}

const CONVERGENCE_LABEL: Record<string, string> = {
  unanimous: '各段冠军一致', majority: '多数段收敛', scattered: '各段冠军分散', no_data: '无有效冠军',
}
const PLATEAU_LABEL: Record<string, string> = { plateau: '高原', slope: '缓坡', peak: '孤峰' }

function robustnessLine(dimension: StrategyHealthDimension): string {
  const s = dimension.summary
  if (!s) return '尚未跑过稳健参数筛选'
  const parts: string[] = []
  if (s.convergence_label) parts.push(CONVERGENCE_LABEL[String(s.convergence_label)] ?? String(s.convergence_label))
  if (s.plateau_label) parts.push(PLATEAU_LABEL[String(s.plateau_label)] ?? String(s.plateau_label))
  if (typeof s.best_score === 'number') parts.push(`稳健分 ${s.best_score.toFixed(2)}`)
  return parts.join(' · ') || '尚无持久化结论'
}

function walkforwardLine(dimension: StrategyHealthDimension): string {
  const s = dimension.summary
  if (!s) return '尚未跑过滚动样本外检验'
  const parts: string[] = []
  if (typeof s.n_folds === 'number') parts.push(`${s.n_folds} 折`)
  if (typeof s.compounded_oos_return === 'number') parts.push(`OOS 复合 ${(s.compounded_oos_return * 100).toFixed(1)}%`)
  if (typeof s.degradation === 'number') parts.push(`IS→OOS 退化 ${s.degradation.toFixed(2)}`)
  return parts.join(' · ') || '尚无持久化结论'
}

function paperLine(dimension: StrategyHealthDimension): string {
  const s = dimension.summary
  if (!s) return '未接入自动跟单'
  const rounds = typeof s.n_rounds === 'number' ? s.n_rounds : 0
  const min = typeof s.min_rounds === 'number' ? s.min_rounds : 10
  if (rounds < min) return `回合 ${rounds}/${min}，样本不足`
  const parts = [`回合 ${rounds}`]
  if (typeof s.win_rate === 'number') parts.push(`胜率 ${(s.win_rate * 100).toFixed(0)}%`)
  const deviations = Array.isArray(s.deviations) ? s.deviations : []
  if (deviations.length > 0) {
    parts.push(`偏离回测基线: ${deviations.map(d => (d === 'win_rate' ? '胜率' : '盈亏比')).join('、')}`)
  }
  return parts.join(' · ')
}

function dimensionLine(key: string, dimension: StrategyHealthDimension): string {
  if (key === 'evidence') return evidenceLine(dimension)
  if (key === 'guardian') return guardianLine(dimension)
  if (key === 'robustness') return robustnessLine(dimension)
  if (key === 'walkforward') return walkforwardLine(dimension)
  if (key === 'paper_consistency') return paperLine(dimension)
  return dimension.summary ? '' : '尚无持久化结论'
}

// ===== 回测基线 =====

const pct = (v: number | null) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`)
const num = (v: number | null) => (v == null ? '—' : v.toFixed(2))

function BaselineGrid({ baseline }: { baseline: NonNullable<StrategyHealthReport['baseline']> }) {
  const items: [string, string][] = [
    ['总收益', pct(baseline.total_return)],
    ['年化', pct(baseline.annual_return)],
    ['最大回撤', pct(baseline.max_drawdown)],
    ['夏普', num(baseline.sharpe)],
    ['胜率', pct(baseline.win_rate)],
    ['盈亏比', num(baseline.profit_factor)],
  ]
  return (
    <div className="grid grid-cols-3 gap-2">
      {items.map(([label, value]) => (
        <div key={label} className="rounded-btn border border-border/60 bg-elevated/40 px-2 py-1.5">
          <div className="text-[10px] text-muted">{label}</div>
          <div className="text-xs font-mono font-medium text-foreground">{value}</div>
        </div>
      ))}
    </div>
  )
}

// ===== 因子归因 (最近一次正式回测的入场信号日快照对比) =====

const fmtMean = (v: number | null) => (v == null ? '—' : v.toFixed(3))

function AttributionBlock({ attribution }: { attribution: NonNullable<StrategyHealthReport['factor_attribution']> }) {
  const factors = [...attribution.factors]
    .sort((a, b) => Math.abs((b.win_mean ?? 0) - (b.lose_mean ?? 0)) - Math.abs((a.win_mean ?? 0) - (a.lose_mean ?? 0)))
    .slice(0, 5)
  if (factors.length === 0) return null
  return (
    <div>
      <div className="mb-1.5 text-[10px] text-muted">
        因子归因（最近回测 · 胜单 {attribution.n_win} / 败单 {attribution.n_lose}，差值为正 = 该因子有正筛选力）
      </div>
      <div className="space-y-1">
        {factors.map(f => {
          const diff = (f.win_mean ?? 0) - (f.lose_mean ?? 0)
          return (
            <div key={f.factor} className="flex items-center gap-2 rounded-btn border border-border/60 px-2.5 py-1.5 text-[10px]">
              <span className="min-w-0 flex-1 truncate font-mono text-foreground">{f.factor}</span>
              <span className="shrink-0 text-muted">胜 {fmtMean(f.win_mean)} / 败 {fmtMean(f.lose_mean)}</span>
              <span className={`shrink-0 font-mono font-medium ${diff >= 0 ? 'text-emerald-400' : 'text-red-400'}`}>
                {diff >= 0 ? '+' : ''}{diff.toFixed(3)}
              </span>
            </div>
          )
        })}
      </div>
    </div>
  )
}

// ===== 体检弹窗 =====

interface StrategyHealthModalProps {
  strategyId: string
  strategyName: string
  onClose: () => void
}

export function StrategyHealthModal({ strategyId, strategyName, onClose }: StrategyHealthModalProps) {
  const query = useQuery({
    queryKey: QK.strategyHealth(strategyId),
    queryFn: () => api.strategyHealth(strategyId),
  })
  const report = query.data
  const overallMeta = report ? (HEALTH_OVERALL_META[report.overall] ?? HEALTH_OVERALL_META.unknown) : null

  return (
    <Modal onClose={onClose} ariaLabel="策略体检" panelClassName="w-[92vw] max-w-md bg-surface border border-border rounded-card shadow-xl">
      <div className="flex items-center justify-between border-b border-border/70 px-4 py-3">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-sm font-medium text-foreground truncate">策略体检 · {strategyName}</span>
          {overallMeta && (
            <span className={`inline-flex shrink-0 items-center gap-1 rounded-full border border-border/60 px-2 py-0.5 text-[10px] ${overallMeta.textCls}`}>
              <span className={`h-1.5 w-1.5 rounded-full ${overallMeta.dotCls}`} />
              {overallMeta.label}
            </span>
          )}
        </div>
        <button type="button" onClick={onClose} className="rounded p-1 text-muted hover:bg-elevated hover:text-foreground" aria-label="关闭">✕</button>
      </div>

      <div className="max-h-[70vh] overflow-y-auto px-4 py-3">
        {query.isPending && (
          <div className="space-y-2 py-1">
            {[0, 1, 2].map(i => <div key={i} className="h-9 rounded-btn bg-elevated animate-pulse" />)}
          </div>
        )}
        {query.isError && (
          <ErrorState title="体检报告加载失败" hint="请确认后端已升级到支持体检端点的版本" onRetry={() => query.refetch()} />
        )}
        {report && (
          <div className="space-y-3">
            <div className="space-y-1.5">
              {DIMENSION_ORDER.map(key => {
                const dimension = report.dimensions[key]
                if (!dimension) return null
                const meta = DIMENSION_META[key]
                const status = HEALTH_STATUS_META[dimension.status] ?? HEALTH_STATUS_META.unknown
                const line = dimensionLine(key, dimension)
                return (
                  <div key={key} className="flex items-center gap-2 rounded-btn border border-border/60 px-2.5 py-2">
                    <span className={`h-2 w-2 shrink-0 rounded-full ${status.dotCls}`} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-medium text-foreground">{meta.label}</span>
                        <span className={`text-[10px] ${status.textCls}`}>{status.label}</span>
                      </div>
                      {line && <div className="mt-0.5 truncate text-[10px] text-muted">{line}</div>}
                    </div>
                    <Link to={meta.to} onClick={onClose} className="shrink-0 text-[10px] text-accent hover:underline">
                      {meta.linkLabel}
                    </Link>
                  </div>
                )
              })}
            </div>

            {report.baseline && (
              <div>
                <div className="mb-1.5 text-[10px] text-muted">回测基线（最近一次核查运行，仅展示不参与分级）</div>
                <BaselineGrid baseline={report.baseline} />
              </div>
            )}

            {report.factor_attribution && <AttributionBlock attribution={report.factor_attribution} />}

            <p className="text-[10px] leading-relaxed text-muted/80">{report.disclaimer}</p>
          </div>
        )}
      </div>
    </Modal>
  )
}
