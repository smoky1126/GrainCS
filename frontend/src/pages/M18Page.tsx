import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Archive,
  CalendarDays,
  CheckCircle2,
  Download,
  ExternalLink,
  Info,
  RefreshCw,
  UploadCloud,
  X,
} from 'lucide-react'
import { api } from '../api'
import { PageHeader, useToast } from '../components/ui'
import type { M18MatrixCell } from '../types'

function formatHkDateOffset(offsetDays = 0): string {
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Hong_Kong',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(new Date())
    const y = Number(parts.find((p) => p.type === 'year')?.value)
    const m = Number(parts.find((p) => p.type === 'month')?.value)
    const d = Number(parts.find((p) => p.type === 'day')?.value)
    if (y && m && d) {
      const dt = new Date(Date.UTC(y, m - 1, d + offsetDays))
      return dt.toISOString().slice(0, 10)
    }
  } catch {
    // Fallback below
  }
  const d = new Date()
  d.setDate(d.getDate() + offsetDays)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function statusPill(status: M18MatrixCell['status']) {
  if (status === 'uploaded') {
    return { label: '已上傳 M18', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' }
  }
  if (status === 'downloaded') {
    return { label: '已下載', cls: 'bg-sky-50 text-sky-700 border-sky-200' }
  }
  return { label: '待匯出', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
}

function healthStyle(health: M18MatrixCell['health']) {
  if (health === 'ok') {
    return { dot: 'bg-emerald-500', border: 'border-[#E7E1D8] hover:border-emerald-300', label: '資料正常' }
  }
  if (health === 'warning') {
    return { dot: 'bg-amber-500', border: 'border-amber-200 bg-amber-50/25', label: '需留意' }
  }
  return { dot: 'bg-rose-500', border: 'border-rose-200/80 bg-rose-50/25', label: '缺少分頁' }
}

const DEFAULT_SHOPS = [
  { code: 'TKS', label: '太古 TKS' },
  { code: 'JD', label: '佐敦 JD' },
  { code: 'TW', label: '荃灣 TW' },
  { code: 'HKU', label: '西環 HKU' },
  { code: 'WC', label: '灣仔 WC' },
]

const DEFAULT_CATEGORIES = [
  { code: 'BREAD', label: '麵包' },
  { code: 'PASTRY', label: '甜品' },
  { code: 'GROCERY', label: '雜貨' },
]

export function M18Page() {
  const qc = useQueryClient()
  const toast = useToast()
  const [targetDate, setTargetDate] = useState<string>(() => formatHkDateOffset(-1))
  const [exportFmt, setExportFmt] = useState<'xlsx' | 'csv'>('xlsx')
  const [inspectCell, setInspectCell] = useState<M18MatrixCell | null>(null)
  const [refreshTick, setRefreshTick] = useState(0)

  useEffect(() => {
    if (!inspectCell) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setInspectCell(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [inspectCell])

  const { data, isLoading, isFetching, refetch } = useQuery({
    queryKey: ['m18-matrix', targetDate, refreshTick],
    queryFn: () => api.getM18Matrix(targetDate, refreshTick > 0),
  })

  const statusMut = useMutation({
    mutationFn: api.updateM18Status,
    onSuccess: (_res, vars) => {
      qc.invalidateQueries({ queryKey: ['m18-matrix'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      toast.success(
        vars.status === 'uploaded'
          ? `已標記 ${vars.shop_code} ${vars.category} 為已上傳 M18`
          : `已更新 ${vars.shop_code} ${vars.category} 狀態`,
      )
    },
    onError: (err) => toast.error(`更新狀態失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const cellMap = new Map<string, M18MatrixCell>()
  for (const c of data?.cells || []) {
    cellMap.set(`${c.shop_code}:${c.category}`, c)
  }

  const handleToggleUploaded = (cell: M18MatrixCell) => {
    const nextStatus = cell.status === 'uploaded' ? 'downloaded' : 'uploaded'
    statusMut.mutate({
      target_date: cell.target_date,
      shop_code: cell.shop_code,
      category: cell.category,
      status: nextStatus,
    })
  }

  const handleDownloadFile = (cell: M18MatrixCell, fmtOverride?: 'xlsx' | 'csv') => {
    const fmt = fmtOverride || exportFmt
    const url = `/api/m18/export-csv?target_date=${encodeURIComponent(
      cell.target_date,
    )}&shop=${encodeURIComponent(cell.shop_code)}&category=${encodeURIComponent(
      cell.category,
    )}&fmt=${fmt}`
    window.open(url, '_blank')
    window.setTimeout(() => qc.invalidateQueries({ queryKey: ['m18-matrix'] }), 1200)
  }

  const handleDownloadZip = () => {
    const url = `/api/m18/export-zip?target_date=${encodeURIComponent(targetDate)}&fmt=${exportFmt}`
    window.open(url, '_blank')
    window.setTimeout(() => qc.invalidateQueries({ queryKey: ['m18-matrix'] }), 1800)
  }

  const summary = data?.summary
  const uploadedCount = summary?.uploaded ?? 0
  const totalCount = summary?.total ?? 15
  const uploadPct = totalCount > 0 ? Math.min(100, Math.round((uploadedCount / totalCount) * 100)) : 0
  const shops = data?.shops || DEFAULT_SHOPS
  const categories = data?.categories || DEFAULT_CATEGORIES

  const renderCellCard = (cell: M18MatrixCell, showCatLabel = false) => {
    const hs = healthStyle(cell.health)
    const sp = statusPill(cell.status)
    const warnCount = cell.warnings.filter((w) => w.severity !== 'info').length

    return (
      <div className={`rounded-2xl border p-3.5 transition-all ${hs.border}`}>
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs font-bold text-stone-800">
            <span className={`h-2 w-2 rounded-full shrink-0 ${hs.dot}`} />
            {showCatLabel ? `${cell.category_label} · ${hs.label}` : hs.label}
          </span>
          <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold shrink-0 ${sp.cls}`}>
            {sp.label}
          </span>
        </div>

        <div className="mt-2 flex items-baseline justify-between text-xs gap-2">
          <span className="text-stone-500 tabular-nums">
            {cell.available ? `${cell.row_count} 項 · 售 ${cell.total_sold} 件` : '未找到分頁'}
          </span>
          {cell.available && (
            <span className="font-bold text-stone-900 tabular-nums">
              ${cell.total_sales.toLocaleString('en-HK', { maximumFractionDigits: 0 })}
            </span>
          )}
        </div>

        {cell.warnings.length > 0 && (
          <button
            type="button"
            onClick={() => setInspectCell(cell)}
            className="mt-2 w-full text-left rounded-xl bg-white/90 border border-amber-200/80 px-2.5 py-1.5 text-[11px] text-amber-900 hover:bg-amber-50 flex items-center justify-between gap-2 transition-colors"
          >
            <span className="truncate flex items-center gap-1">
              <AlertTriangle className="h-3 w-3 shrink-0 text-amber-600" />
              <span className="truncate">{cell.warnings[0].message}</span>
            </span>
            {warnCount > 1 && (
              <span className="shrink-0 font-bold text-[10px] text-amber-700 tabular-nums">
                +{warnCount - 1}
              </span>
            )}
          </button>
        )}

        <div className="mt-3 flex items-center gap-1.5">
          <button
            type="button"
            disabled={!cell.available}
            onClick={() => handleDownloadFile(cell)}
            className="flex-1 inline-flex items-center justify-center gap-1 rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-2.5 py-1.5 text-[11px] font-semibold text-stone-800 hover:border-amber-400 hover:bg-amber-50/70 hover:text-amber-900 disabled:opacity-35 transition-colors"
          >
            <Download className="h-3 w-3 text-amber-700" />
            下載 {exportFmt.toUpperCase()}
          </button>

          <button
            type="button"
            onClick={() => handleToggleUploaded(cell)}
            disabled={statusMut.isPending}
            className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-[11px] font-semibold transition-colors ${
              cell.status === 'uploaded'
                ? 'border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5] hover:text-stone-900'
            }`}
          >
            <CheckCircle2 className="h-3 w-3" />
            {cell.status === 'uploaded' ? '已傳' : '標記已傳'}
          </button>

          {cell.web_view_link && (
            <a
              href={cell.web_view_link}
              target="_blank"
              rel="noreferrer"
              title="在 Google Sheets 開啟原表"
              className="rounded-xl border border-[#E7E1D8] bg-white p-1.5 text-stone-400 hover:text-stone-800 hover:bg-[#FAF8F5] transition-colors"
            >
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className="space-y-5">
      {/* Compact Editorial Header */}
      <PageHeader
        title="M18 每日出貨匯出中心"
        subtitle="自動掃描 5 間分店 × 3 大類別當日出貨分頁，預設匯出保留格線的 Excel (.xlsx) 或 UTF-8 CSV 供 M18 匯入"
        actions={
          <>
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs shadow-2xs">
              <CalendarDays className="h-3.5 w-3.5 text-amber-700 shrink-0" />
              <input
                type="date"
                value={targetDate}
                onChange={(e) => setTargetDate(e.target.value)}
                className="bg-transparent font-semibold text-stone-800 focus:outline-none tabular-nums"
              />
            </div>

            <div className="inline-flex rounded-xl border border-[#E7E1D8] bg-white p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setTargetDate(formatHkDateOffset(-1))}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition-colors ${
                  targetDate === formatHkDateOffset(-1)
                    ? 'bg-[#F2EADF] text-stone-900'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                昨日
              </button>
              <button
                type="button"
                onClick={() => setTargetDate(formatHkDateOffset(0))}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition-colors ${
                  targetDate === formatHkDateOffset(0)
                    ? 'bg-[#F2EADF] text-stone-900'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                今日
              </button>
            </div>

            <button
              type="button"
              onClick={() => {
                setRefreshTick((t) => t + 1)
                refetch()
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
            >
              <RefreshCw className={`h-3.5 w-3.5 text-amber-700 ${isFetching ? 'animate-spin' : ''}`} />
              重新掃描
            </button>

            <div className="inline-flex rounded-xl border border-[#E7E1D8] bg-white p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setExportFmt('xlsx')}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition-colors ${
                  exportFmt === 'xlsx'
                    ? 'bg-[#F2EADF] text-stone-900'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                Excel (保留格線)
              </button>
              <button
                type="button"
                onClick={() => setExportFmt('csv')}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition-colors ${
                  exportFmt === 'csv'
                    ? 'bg-[#F2EADF] text-stone-900'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                CSV
              </button>
            </div>

            <button
              type="button"
              disabled={!summary || summary.available === 0}
              onClick={handleDownloadZip}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-40 transition-colors"
            >
              <Archive className="h-3.5 w-3.5" />
              一鍵打包全部 {exportFmt.toUpperCase()}
            </button>

            {data?.m18_portal_url && (
              <a
                href={data.m18_portal_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:border-amber-300 hover:bg-[#FAF8F5] transition-colors"
              >
                <UploadCloud className="h-3.5 w-3.5 text-amber-700" />
                開啟 M18
                <ExternalLink className="h-3 w-3 text-stone-400" />
              </a>
            )}
          </>
        }
      />

      {/* Drive Setup Alert */}
      {data && (!data.drive_ready || data.drive_error || (summary && summary.available === 0 && !isFetching)) && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50/75 p-4 flex items-start gap-3">
          <Info className="h-4.5 w-4.5 text-amber-700 shrink-0 mt-0.5" />
          <div className="text-xs text-amber-950 space-y-1">
            <div className="font-bold">
              {data.drive_error || '尚未偵測到當月出貨 Google Sheet'}
            </div>
            <p className="text-amber-900/80 leading-relaxed">
              請確認 Google Drive「出貨 Google Sheet」資料夾已分享給系統帳號並設定正確日期，再按「重新掃描」。
            </p>
          </div>
        </div>
      )}

      {/* 4 Summary KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          <div className="text-xs font-semibold text-stone-500">已偵測分頁（{data?.day_tab || '—'} 號）</div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-stone-900 tabular-nums">
              {isLoading ? '—' : summary?.available ?? 0}
            </span>
            <span className="text-xs text-stone-400 tabular-nums">/ {totalCount} 張表</span>
          </div>
        </div>

        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          <div className="text-xs font-semibold text-stone-500">資料健康檢查</div>
          <div className="mt-2.5 flex items-baseline gap-3 text-sm font-bold tabular-nums">
            <span className="text-emerald-700">{summary?.healthy ?? 0} 正常</span>
            <span className="text-amber-600">{summary?.warnings ?? 0} 警示</span>
            <span className="text-rose-600">{summary?.errors ?? 0} 缺漏</span>
          </div>
        </div>

        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>M18 上傳進度</span>
            <span className="font-bold text-emerald-700 tabular-nums">{uploadPct}%</span>
          </div>
          <div className="mt-1.5 flex items-baseline gap-1.5">
            <span className="text-2xl font-bold text-emerald-700 tabular-nums">{uploadedCount}</span>
            <span className="text-xs text-stone-400 tabular-nums">
              / {totalCount}（已下載 {summary?.downloaded ?? 0}）
            </span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[#F5F0E8]">
            <div
              style={{ width: `${uploadPct}%` }}
              className="h-full rounded-full bg-emerald-600 transition-all duration-300"
            />
          </div>
        </div>

        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          <div className="text-xs font-semibold text-stone-500">當日 5 店銷售總額</div>
          <div className="mt-2 text-2xl font-bold text-stone-900 tabular-nums">
            HK$ {(summary?.total_sales ?? 0).toLocaleString('en-HK', { maximumFractionDigits: 0 })}
          </div>
        </div>
      </div>

      {/* Mobile (< md) Stacked Shop Cards */}
      <div className="md:hidden space-y-4">
        {shops.map((shop) => {
          const shopUploaded = categories.filter(
            (c) => cellMap.get(`${shop.code}:${c.code}`)?.status === 'uploaded',
          ).length
          return (
            <div
              key={shop.code}
              className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]"
            >
              <div className="px-4 py-3 border-b border-[#E7E1D8] bg-[#FAF8F5] flex items-center justify-between">
                <span className="text-sm font-bold text-stone-900">{shop.label}</span>
                <span className="text-xs font-semibold text-stone-500 tabular-nums">
                  {shopUploaded} / 3 已上傳
                </span>
              </div>
              <div className="p-3 space-y-2.5">
                {categories.map((cat) => {
                  const cell = cellMap.get(`${shop.code}:${cat.code}`)
                  if (isLoading || !cell) {
                    return <div key={cat.code} className="h-24 rounded-2xl bg-[#FAF8F5] animate-pulse" />
                  }
                  return <div key={cat.code}>{renderCellCard(cell, true)}</div>
                })}
              </div>
            </div>
          )
        })}
      </div>

      {/* Desktop (md+) 5 Shops × 3 Categories Matrix */}
      <div className="hidden md:block rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
        <div className="px-5 py-3.5 border-b border-[#E7E1D8] bg-[#FAF8F5]/80 flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold text-stone-900 tabular-nums">
              5 間分店 × 3 大類別狀態（{targetDate} · 分頁「{data?.day_tab || '—'}」）
            </h2>
            <p className="text-xs text-stone-500 mt-0.5">
              下載即自動標記「已下載」，匯入 M18 後按「標記已傳」追蹤每日進度。
            </p>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[#E7E1D8] text-xs font-semibold text-stone-500 bg-[#FAF8F5]/40">
                <th className="py-3 px-5 w-36">分店</th>
                {categories.map((cat) => (
                  <th key={cat.code} className="py-3 px-3.5">
                    {cat.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E7E1D8]/70">
              {shops.map((shop) => {
                const shopUploaded = categories.filter(
                  (c) => cellMap.get(`${shop.code}:${c.code}`)?.status === 'uploaded',
                ).length
                return (
                  <tr key={shop.code} className="align-top">
                    <td className="py-4 px-5 font-bold text-sm text-stone-900 whitespace-nowrap">
                      <div>{shop.label}</div>
                      <div className="text-[11px] font-medium text-stone-400 mt-0.5 tabular-nums">
                        {shopUploaded} / 3 已上傳
                      </div>
                    </td>
                    {categories.map((cat) => {
                      const cell = cellMap.get(`${shop.code}:${cat.code}`)
                      if (isLoading || !cell) {
                        return (
                          <td key={cat.code} className="py-3.5 px-3">
                            <div className="h-28 rounded-2xl bg-[#FAF8F5] animate-pulse" />
                          </td>
                        )
                      }
                      return (
                        <td key={cat.code} className="py-3 px-3 min-w-[235px]">
                          {renderCellCard(cell, false)}
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Warning Details Modal (Esc closable) */}
      {inspectCell && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/35 backdrop-blur-[2px] p-4 animate-fade-in"
          onClick={() => setInspectCell(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="出貨表檢查詳情"
            className="w-full max-w-lg rounded-2xl border border-[#E7E1D8] bg-white p-5 sm:p-6 shadow-2xl space-y-4 animate-scale-in"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-base font-bold text-stone-900">
                  {inspectCell.shop_label} · {inspectCell.category_label}（{inspectCell.target_date}）
                </h3>
                <p className="text-xs text-stone-400 mt-0.5">{inspectCell.sheet_name || 'Google Sheet'}</p>
              </div>
              <button
                type="button"
                onClick={() => setInspectCell(null)}
                aria-label="關閉 (Esc)"
                className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-2">
              {inspectCell.warnings.map((w, idx) => (
                <div
                  key={idx}
                  className={`rounded-xl border p-3 text-xs leading-relaxed ${
                    w.severity === 'error'
                      ? 'border-rose-200 bg-rose-50 text-rose-900'
                      : w.severity === 'warning'
                        ? 'border-amber-200 bg-amber-50 text-amber-950'
                        : 'border-[#E7E1D8] bg-[#FAF8F5] text-stone-700'
                  }`}
                >
                  <div className="font-semibold">{w.message}</div>
                </div>
              ))}
            </div>

            <div className="flex justify-end gap-2 pt-1">
              {inspectCell.web_view_link && (
                <a
                  href={inspectCell.web_view_link}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  前往試算表修正
                </a>
              )}
              {inspectCell.available && (
                <button
                  type="button"
                  onClick={() => {
                    handleDownloadFile(inspectCell)
                    setInspectCell(null)
                  }}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-800 shadow-xs"
                >
                  <Download className="h-3.5 w-3.5" />
                  仍然下載 {exportFmt.toUpperCase()}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
