import type { HealthOverall, HealthStatus } from '@/lib/api'

// ===== 体检状态视觉口径 (徽标与体检弹窗共用, 不建第二份映射) =====

export const HEALTH_OVERALL_META: Record<HealthOverall, { label: string; dotCls: string; textCls: string }> = {
  healthy: { label: '健康', dotCls: 'bg-emerald-500', textCls: 'text-emerald-400' },
  watch: { label: '观察', dotCls: 'bg-amber-400', textCls: 'text-amber-400' },
  risky: { label: '风险', dotCls: 'bg-red-500', textCls: 'text-red-400' },
  unknown: { label: '未验证', dotCls: 'bg-muted/40', textCls: 'text-muted' },
}

export const HEALTH_STATUS_META: Record<HealthStatus, { label: string; dotCls: string; textCls: string }> = {
  pass: { label: '通过', dotCls: 'bg-emerald-500', textCls: 'text-emerald-400' },
  warn: { label: '关注', dotCls: 'bg-amber-400', textCls: 'text-amber-400' },
  fail: { label: '未通过', dotCls: 'bg-red-500', textCls: 'text-red-400' },
  unknown: { label: '未验证', dotCls: 'bg-muted/40', textCls: 'text-muted' },
}

interface StrategyHealthBadgeProps {
  overall: HealthOverall
  onClick: () => void
}

/** 策略卡片右上角的体检状态点 — 点击打开体检报告, 不触发卡片本身的运行。 */
export function StrategyHealthBadge({ overall, onClick }: StrategyHealthBadgeProps) {
  const meta = HEALTH_OVERALL_META[overall] ?? HEALTH_OVERALL_META.unknown
  return (
    <button
      type="button"
      onClick={event => { event.stopPropagation(); onClick() }}
      title={`策略体检: ${meta.label} — 点击查看体检报告`}
      aria-label={`策略体检: ${meta.label}`}
      className="rounded p-0.5 transition-colors hover:bg-elevated"
    >
      <span className={`block h-2 w-2 rounded-full ${meta.dotCls}`} />
    </button>
  )
}
