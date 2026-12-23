import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  ExternalLink,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Wrench,
} from 'lucide-react'
import { api } from '../api'
import { useToast } from './ui'
import type { OrderRecord, UserRole, WatchdogFinding } from '../types'

interface OpsWatchdogCardProps {
  userRole: UserRole
  onSelectOrder: (order: OrderRecord) => void
}

const CATEGORY_LABELS: Record<string, { label: string; cls: string }> = {
  sync_drift: { label: '試算表同步差異', cls: 'bg-rose-100 text-rose-800' },
  ai_contradiction: { label: 'AI 語意矛盾', cls: 'bg-amber-100 text-amber-900' },
  channel_health: { label: '系統連線', cls: 'bg-stone-200 text-stone-800' },
  qty_outlier: { label: '落貨表異常', cls: 'bg-sky-100 text-sky-800' },
  m18_cutoff: { label: 'M18 截數', cls: 'bg-orange-100 text-orange-800' },
}

function formatHkShort(iso: string): string {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    if (Number.isNaN(d.getTime())) return iso.slice(5, 16)
    return new Intl.DateTimeFormat('zh-HK', {
      timeZone: 'Asia/Hong_Kong',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(d)
  } catch {
    return iso.slice(5, 16)
  }
}

export function OpsWatchdogCard({ userRole, onSelectOrder }: OpsWatchdogCardProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const canAct = userRole === 'admin' || userRole === 'cs'
  const [openingOrderId, setOpeningOrderId] = useState<string | null>(null)
  const [healingId, setHealingId] = useState<number | null>(null)

  const { data, isLoading } = useQuery({
    queryKey: ['watchdog-latest'],
    queryFn: api.getWatchdogLatest,
    staleTime: 30_000,
  })

  const runMut = useMutation({
    mutationFn: () => api.runWatchdog(true),
    onSuccess: (res) => {
      qc.setQueryData(['watchdog-latest'], res)
      if (res.counts.total === 0) {
        toast.success(`AI 系統巡檢完成（健康度 ${res.run?.health_score ?? 100}/100），暫無異常！`)
      } else {
        toast.info(
          `AI 巡檢完成：發現 ${res.counts.critical} 項緊急、${res.counts.warning} 項提醒項目`,
        )
      }
    },
    onError: (err) => {
      toast.error(`執行 AI 巡檢失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const healMut = useMutation({
    mutationFn: (findingId: number) => {
      setHealingId(findingId)
      return api.healWatchdogFinding(findingId)
    },
    onSuccess: (res) => {
      setHealingId(null)
      qc.invalidateQueries({ queryKey: ['watchdog-latest'] })
      qc.invalidateQueries({ queryKey: ['orders'] })
      if (res.healed) {
        toast.success(
          `已自動重新同步至 AppSheet 試算表${res.sheet_sync?.row ? `（第 ${res.sheet_sync.row} 列）` : ''}`,
        )
      } else {
        toast.error(res.sheet_sync?.detail || '自動修復同步未成功，請開啟訂單確認')
      }
    },
    onError: (err) => {
      setHealingId(null)
      toast.error(`修復失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const dismissMut = useMutation({
    mutationFn: (findingId: number) => api.dismissWatchdogFinding(findingId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['watchdog-latest'] })
      toast.success('已標記處理，此項目不會再重複提醒')
    },
    onError: (err) => {
      toast.error(`標記失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const handleOpenOrder = async (f: WatchdogFinding) => {
    if (!f.order_id) return
    setOpeningOrderId(f.order_id)
    try {
      const detail = await api.getOrderDetail(f.order_id)
      onSelectOrder(detail.order)
    } catch (err) {
      toast.error(`無法開啟訂單：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setOpeningOrderId(null)
    }
  }

  if (!canAct) return null

  const score = data?.run?.health_score ?? 100
  const findings = data?.findings || []
  const heartbeats = Object.entries(data?.heartbeats || {})
  const scoreTone =
    score >= 90
      ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
      : score >= 70
        ? 'bg-amber-50 border-amber-200 text-amber-900'
        : 'bg-rose-50 border-rose-200 text-rose-800'

  return (
    <div className="rounded-2xl border border-[#E7E1D8] bg-white shadow-[0_1px_2px_rgba(28,25,23,0.03)] overflow-hidden">
      {/* Header Strip */}
      <div className="px-4 sm:px-5 py-3.5 border-b border-[#E7E1D8] bg-gradient-to-r from-[#FAF8F5] via-white to-amber-50/35 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5 min-w-0">
          <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-amber-100/90 text-amber-800 shrink-0">
            <Activity className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-bold text-stone-900">AI 系統健康巡檢</h2>
              {data?.has_run && (
                <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-bold tabular-nums ${scoreTone}`}>
                  健康度 {score}/100
                </span>
              )}
              {data?.run?.ai_engine && data.run.ai_engine !== 'deterministic_only' && (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 border border-amber-200/80 px-2 py-0.5 text-[10px] font-semibold text-amber-900">
                  <Sparkles className="h-2.5 w-2.5" />
                  {data.run.ai_engine}
                </span>
              )}
            </div>
            <div className="text-[11px] text-stone-500 mt-0.5">
              {data?.run ? (
                <>
                  上次巡檢：{formatHkShort(data.run.created_at)} · 核對 {data.run.orders_checked} 張訂單
                  {data.run.ai_orders_scanned > 0 ? ` · AI 語意分析 ${data.run.ai_orders_scanned} 張` : ''}
                </>
              ) : (
                '自動比對 GrainCS ↔ AppSheet 試算表同步狀態，並以 AI 掃描備註與對話異常'
              )}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Compact Channel Heartbeat Pills */}
          <div className="hidden xl:flex items-center gap-1.5 mr-1">
            {heartbeats.map(([key, hb]) => (
              <span
                key={key}
                title={hb.last_at ? `最後活動：${formatHkShort(hb.last_at)}` : hb.label}
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                  hb.ok
                    ? 'border-emerald-200/80 bg-emerald-50/70 text-emerald-800'
                    : 'border-stone-200 bg-stone-50 text-stone-500'
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${hb.ok ? 'bg-emerald-500' : 'bg-stone-400'}`} />
                {hb.label}
              </span>
            ))}
          </div>

          <button
            type="button"
            disabled={runMut.isPending}
            onClick={() => runMut.mutate()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-50 transition-colors"
          >
            {runMut.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            {runMut.isPending ? '巡檢中…' : '立即 AI 巡檢'}
          </button>
        </div>
      </div>

      {/* Body */}
      <div className="px-4 sm:px-5 py-3.5 space-y-3">
        {isLoading ? (
          <div className="flex items-center gap-2 text-xs text-stone-400 py-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-amber-700" />
            載入巡檢狀態…
          </div>
        ) : !data?.has_run ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed border-[#D6CEC2] bg-[#FAF8F5] px-4 py-3 text-xs text-stone-600">
            <span className="inline-flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-amber-700 shrink-0" />
              尚未執行過巡檢。按右上角「立即 AI 巡檢」檢查同步狀態與未來 72 小時訂單（系統亦會每 30 分鐘自動巡檢）。
            </span>
          </div>
        ) : findings.length === 0 ? (
          <div className="flex items-center gap-2.5 rounded-xl border border-emerald-200/80 bg-emerald-50/50 px-3.5 py-2.5 text-xs text-emerald-900">
            <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
            <span className="font-medium leading-relaxed">
              {data.run?.summary_zh || '系統運作正常，所有訂單與 AppSheet 試算表均同步一致。'}
            </span>
          </div>
        ) : (
          <>
            {data.run?.summary_zh && (
              <div className="rounded-xl bg-[#FAF8F5] border border-[#E7E1D8] px-3.5 py-2.5 text-xs text-stone-700 leading-relaxed flex items-start gap-2">
                <Sparkles className="h-3.5 w-3.5 text-amber-700 shrink-0 mt-0.5" />
                <span>{data.run.summary_zh}</span>
              </div>
            )}

            <div className="divide-y divide-[#E7E1D8]/70 rounded-xl border border-[#E7E1D8] overflow-hidden">
              {findings.map((f) => {
                const cat = CATEGORY_LABELS[f.category] || {
                  label: f.category,
                  cls: 'bg-stone-100 text-stone-700',
                }
                const isCrit = f.severity === 'critical'
                return (
                  <div
                    key={f.id}
                    className={`px-3.5 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 ${
                      isCrit ? 'bg-rose-50/35' : 'bg-white'
                    }`}
                  >
                    <div className="min-w-0 flex items-start gap-2.5">
                      {isCrit ? (
                        <AlertCircle className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
                      ) : (
                        <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
                      )}
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className={`rounded-md px-1.5 py-0.5 text-[10px] font-bold ${cat.cls}`}>
                            {cat.label}
                          </span>
                          <span className="text-xs font-bold text-stone-900">{f.title}</span>
                        </div>
                        {f.detail && (
                          <p className="text-xs text-stone-600 mt-0.5 leading-relaxed">{f.detail}</p>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 shrink-0 pl-6 sm:pl-0">
                      {f.order_id && (
                        <button
                          type="button"
                          disabled={openingOrderId === f.order_id}
                          onClick={() => handleOpenOrder(f)}
                          className="inline-flex items-center gap-1 rounded-lg border border-[#E7E1D8] bg-white px-2.5 py-1 text-[11px] font-semibold text-stone-700 hover:border-amber-400 hover:text-amber-800 transition-colors"
                        >
                          {openingOrderId === f.order_id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <ExternalLink className="h-3 w-3" />
                          )}
                          檢視 {f.order_name || '訂單'}
                        </button>
                      )}
                      {f.can_auto_heal && (
                        <button
                          type="button"
                          disabled={healMut.isPending && healingId === f.id}
                          onClick={() => healMut.mutate(f.id)}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-700 disabled:opacity-50 transition-colors"
                        >
                          {healMut.isPending && healingId === f.id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <Wrench className="h-3 w-3" />
                          )}
                          一鍵修復同步
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={dismissMut.isPending}
                        onClick={() => dismissMut.mutate(f.id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2.5 py-1 text-[11px] font-semibold text-stone-500 hover:text-stone-800 hover:bg-stone-100 transition-colors"
                      >
                        <Check className="h-3 w-3" />
                        已處理
                      </button>
                    </div>
                  </div>
                )
              })}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
