import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Archive,
  CalendarDays,
  CheckCircle2,
  Download,
  ExternalLink,
  FileSpreadsheet,
  Info,
  RefreshCw,
  UploadCloud,
} from 'lucide-react'
import { api } from '../api'
import type { M18MatrixCell } from '../types'

function formatTodayLocal(offsetDays = 0): string {
  const d = new Date()
  d.setDate(d.getDate() + offsetDays)
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function statusPill(status: M18MatrixCell['status']) {
  if (status === 'uploaded') {
    return { label: '已上傳 M18', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' }
  }
  if (status === 'downloaded') {
    return { label: '已下載 CSV', cls: 'bg-sky-50 text-sky-700 border-sky-200' }
  }
  return { label: '待匯出', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
}

function healthStyle(health: M18MatrixCell['health']) {
  if (health === 'ok') {
    return { dot: 'bg-emerald-500', border: 'border-[#E7E1D8] hover:border-emerald-300', label: '資料正常' }
  }
  if (health === 'warning') {
    return { dot: 'bg-amber-500', border: 'border-amber-200 bg-amber-50/20', label: '需留意' }
  }
  return { dot: 'bg-rose-500', border: 'border-rose-200/80 bg-rose-50/20', label: '缺少分頁' }
}

export function M18Page() {
  const qc = useQueryClient()
  const [targetDate, setTargetDate] = useState<string>(() => formatTodayLocal(-1))
  const [exportFmt, setExportFmt] = useState<'xlsx' | 'csv'>('xlsx')
  const [inspectCell, setInspectCell] = useState<M18MatrixCell | null>(null)
  const [refreshTick, setRefreshTick] = useState(0)

  const { data, isLoading, isFetching, refetch } = useQuery({
    queryKey: ['m18-matrix', targetDate, refreshTick],
    queryFn: () => api.getM18Matrix(targetDate, refreshTick > 0),
  })

  const statusMut = useMutation({
    mutationFn: api.updateM18Status,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['m18-matrix'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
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

  const handleDownloadCsv = (cell: M18MatrixCell, fmtOverride?: 'xlsx' | 'csv') => {
    const fmt = fmtOverride || exportFmt
    const url = `/api/m18/export-csv?target_date=${encodeURIComponent(
      cell.target_date,
    )}&shop=${encodeURIComponent(cell.shop_code)}&category=${encodeURIComponent(
      cell.category,
    )}&fmt=${fmt}`
    window.open(url, '_blank')
    setTimeout(() => qc.invalidateQueries({ queryKey: ['m18-matrix'] }), 1200)
  }

  const handleDownloadZip = () => {
    const url = `/api/m18/export-zip?target_date=${encodeURIComponent(targetDate)}&fmt=${exportFmt}`
    window.open(url, '_blank')
    setTimeout(() => qc.invalidateQueries({ queryKey: ['m18-matrix'] }), 1800)
  }

  const summary = data?.summary

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-[0_2px_10px_rgba(28,25,23,0.03)]">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-amber-100/80 px-3 py-1 text-[11px] font-bold text-amber-900">
              <FileSpreadsheet className="h-3.5 w-3.5" />
              M18 每日出貨單日分頁匯出
            </div>
            <h1 className="mt-2 text-2xl font-bold tracking-tight text-stone-900">
              M18 每日出貨匯出中心
            </h1>
            <p className="mt-1 text-sm text-stone-500">
              自動掃描 5 間分店 × 3 大類別（麵包 / 甜品 / 雜貨）當日分頁，匯出 100% 原格式單日 CSV 供 M18 系統匯入。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs">
              <CalendarDays className="h-3.5 w-3.5 text-amber-700" />
              <input
                type="date"
                value={targetDate}
                onChange={(e) => setTargetDate(e.target.value)}
                className="bg-transparent font-semibold text-stone-800 focus:outline-none tabular-nums"
              />
            </div>

            <button
              type="button"
              onClick={() => setTargetDate(formatTodayLocal(-1))}
              className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-600 hover:bg-[#FAF8F5]"
            >
              昨日
            </button>
            <button
              type="button"
              onClick={() => setTargetDate(formatTodayLocal(0))}
              className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-600 hover:bg-[#FAF8F5]"
            >
              今日
            </button>

            <button
              type="button"
              onClick={() => {
                setRefreshTick((t) => t + 1)
                refetch()
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-stone-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? 'animate-spin text-amber-600' : ''}`} />
              重新掃描
            </button>

            <div className="inline-flex rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setExportFmt('xlsx')}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition-colors ${
                  exportFmt === 'xlsx'
                    ? 'bg-white text-stone-900 shadow-2xs'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                Excel (M18 保留格線)
              </button>
              <button
                type="button"
                onClick={() => setExportFmt('csv')}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition-colors ${
                  exportFmt === 'csv'
                    ? 'bg-white text-stone-900 shadow-2xs'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                CSV (UTF-8)
              </button>
            </div>

            <button
              type="button"
              disabled={!summary || summary.available === 0}
              onClick={handleDownloadZip}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-40 transition-colors"
            >
              <Archive className="h-3.5 w-3.5" />
              一鍵打包全部 {exportFmt.toUpperCase()} (ZIP)
            </button>

            {data?.m18_portal_url && (
              <a
                href={data.m18_portal_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100"
              >
                <UploadCloud className="h-3.5 w-3.5" />
                開啟 M18
                <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </div>
        </div>
      </div>

      {/* Drive Setup Alert (when not yet shared) */}
      {data && (!data.drive_ready || data.drive_error || (summary && summary.available === 0 && !isFetching)) && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50/70 p-4 flex items-start gap-3">
          <Info className="h-5 w-5 text-amber-700 shrink-0 mt-0.5" />
          <div className="text-xs text-amber-950 space-y-1">
            <div className="font-bold text-sm">
              {data.drive_error || '尚未偵測到當月出貨 Google Sheet'}
            </div>
            <p className="text-amber-900/80 leading-relaxed">
              請確認 Google Drive 中的「出貨 Google Sheet」資料夾已分享（檢視者權限）給系統 Service Account，並已在設定檔填入資料夾 ID，然後按右上角「重新掃描」。
            </p>
          </div>
        </div>
      )}

      {/* 4 Summary KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4">
          <div className="text-xs font-semibold text-stone-500">已偵測分頁 ({data?.day_tab || '—'} 號)</div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-stone-900 tabular-nums">
              {isLoading ? '—' : summary?.available ?? 0}
            </span>
            <span className="text-xs text-stone-400 tabular-nums">/ {summary?.total ?? 15} 張表</span>
          </div>
        </div>

        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4">
          <div className="text-xs font-semibold text-stone-500">資料健康檢查</div>
          <div className="mt-2 flex items-baseline gap-3 text-sm font-bold tabular-nums">
            <span className="text-emerald-700">{summary?.healthy ?? 0} 正常</span>
            <span className="text-amber-600">{summary?.warnings ?? 0} 警示</span>
            <span className="text-rose-600">{summary?.errors ?? 0} 缺漏</span>
          </div>
        </div>

        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4">
          <div className="text-xs font-semibold text-stone-500">M18 上傳進度</div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-emerald-700 tabular-nums">
              {summary?.uploaded ?? 0}
            </span>
            <span className="text-xs text-stone-400 tabular-nums">
              / {summary?.total ?? 15} 已完成（已下載 {summary?.downloaded ?? 0}）
            </span>
          </div>
        </div>

        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4">
          <div className="text-xs font-semibold text-stone-500">當日 5 店銷售總額</div>
          <div className="mt-2 text-2xl font-bold text-stone-900 tabular-nums">
            HK$ {(summary?.total_sales ?? 0).toLocaleString('en-HK', { maximumFractionDigits: 0 })}
          </div>
        </div>
      </div>

      {/* 5 Shops × 3 Categories Matrix */}
      <div className="rounded-3xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_4px_rgba(28,25,23,0.03)]">
        <div className="px-6 py-4 border-b border-[#E7E1D8] bg-[#FAF8F5]/70 flex items-center justify-between">
          <div>
            <h2 className="text-sm font-bold text-stone-900">
              5 間分店 × 3 大類別出貨表狀態（{targetDate} · 分頁「{data?.day_tab || '—'}」）
            </h2>
            <p className="text-xs text-stone-500 mt-0.5">
              下載即自動標記「已下載」，上傳至 M18 後點擊右側圓鈕打卡「已上傳 M18」防止漏傳。
            </p>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[#E7E1D8] text-xs font-semibold text-stone-500 bg-[#FAF8F5]/40">
                <th className="py-3.5 px-5 w-36">分店</th>
                {(data?.categories || [
                  { code: 'BREAD', label: '麵包' },
                  { code: 'PASTRY', label: '甜品' },
                  { code: 'GROCERY', label: '雜貨' },
                ]).map((cat) => (
                  <th key={cat.code} className="py-3.5 px-4">
                    {cat.label} ({cat.code})
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E7E1D8]/70">
              {(data?.shops || [
                { code: 'TKS', label: '太古 TKS' },
                { code: 'JD', label: '佐敦 JD' },
                { code: 'TW', label: '荃灣 TW' },
                { code: 'HKU', label: '西環 HKU' },
                { code: 'WC', label: '灣仔 WC' },
              ]).map((shop) => (
                <tr key={shop.code} className="align-top">
                  <td className="py-4 px-5 font-bold text-sm text-stone-900 whitespace-nowrap">
                    <div>{shop.label}</div>
                    <div className="text-[11px] font-normal text-stone-400 mt-0.5">
                      {[...(data?.categories || [])].filter(
                        (c) => cellMap.get(`${shop.code}:${c.code}`)?.status === 'uploaded',
                      ).length}
                      /3 已上傳
                    </div>
                  </td>
                  {(data?.categories || [
                    { code: 'BREAD', label: '麵包' },
                    { code: 'PASTRY', label: '甜品' },
                    { code: 'GROCERY', label: '雜貨' },
                  ]).map((cat) => {
                    const cell = cellMap.get(`${shop.code}:${cat.code}`)
                    if (isLoading || !cell) {
                      return (
                        <td key={cat.code} className="py-4 px-4">
                          <div className="h-28 rounded-2xl bg-stone-100/70 animate-pulse" />
                        </td>
                      )
                    }
                    const hs = healthStyle(cell.health)
                    const sp = statusPill(cell.status)
                    const warnCount = cell.warnings.filter((w) => w.severity !== 'info').length

                    return (
                      <td key={cat.code} className="py-3.5 px-3 min-w-[240px]">
                        <div className={`rounded-2xl border p-3.5 transition-all ${hs.border}`}>
                          <div className="flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 text-xs font-bold text-stone-800">
                              <span className={`h-2 w-2 rounded-full ${hs.dot}`} />
                              {hs.label}
                            </span>
                            <span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${sp.cls}`}>
                              {sp.label}
                            </span>
                          </div>

                          <div className="mt-2.5 flex items-baseline justify-between text-xs">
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
                              className="mt-2 w-full text-left rounded-xl bg-white/80 border border-amber-200/70 px-2.5 py-1.5 text-[11px] text-amber-900 hover:bg-amber-50 flex items-center justify-between gap-2"
                            >
                              <span className="truncate flex items-center gap-1">
                                <AlertTriangle className="h-3 w-3 shrink-0 text-amber-600" />
                                {cell.warnings[0].message}
                              </span>
                              {warnCount > 1 && (
                                <span className="shrink-0 font-bold text-[10px] text-amber-700">
                                  +{warnCount - 1}
                                </span>
                              )}
                            </button>
                          )}

                          <div className="mt-3 flex items-center gap-1.5">
                            <button
                              type="button"
                              disabled={!cell.available}
                              onClick={() => handleDownloadCsv(cell)}
                              className="flex-1 inline-flex items-center justify-center gap-1 rounded-xl bg-stone-900 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-stone-800 disabled:opacity-30 transition-colors"
                            >
                              <Download className="h-3 w-3" />
                              {exportFmt.toUpperCase()}
                            </button>

                            <button
                              type="button"
                              onClick={() => handleToggleUploaded(cell)}
                              disabled={statusMut.isPending}
                              className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-[11px] font-semibold transition-colors ${
                                cell.status === 'uploaded'
                                  ? 'border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                                  : 'border-[#E7E1D8] bg-white text-stone-700 hover:bg-[#FAF8F5]'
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
                                title="在 Google Sheets 開啟"
                                className="rounded-xl border border-[#E7E1D8] bg-white p-1.5 text-stone-500 hover:text-stone-900 hover:bg-[#FAF8F5]"
                              >
                                <ExternalLink className="h-3.5 w-3.5" />
                              </a>
                            )}
                          </div>
                        </div>
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Warning Details Modal */}
      {inspectCell && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 backdrop-blur-xs p-4"
          onClick={() => setInspectCell(null)}
        >
          <div
            className="w-full max-w-lg rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between">
              <div>
                <h3 className="text-base font-bold text-stone-900">
                  {inspectCell.shop_label} · {inspectCell.category_label}（{inspectCell.target_date}）
                </h3>
                <p className="text-xs text-stone-400 mt-0.5">{inspectCell.sheet_name || 'Google Sheet'}</p>
              </div>
              <button
                type="button"
                onClick={() => setInspectCell(null)}
                className="rounded-lg px-2 py-1 text-xs font-semibold text-stone-500 hover:bg-stone-100"
              >
                關閉
              </button>
            </div>

            <div className="space-y-2">
              {inspectCell.warnings.map((w, idx) => (
                <div
                  key={idx}
                  className={`rounded-xl border p-3 text-xs ${
                    w.severity === 'error'
                      ? 'border-rose-200 bg-rose-50 text-rose-900'
                      : w.severity === 'warning'
                      ? 'border-amber-200 bg-amber-50 text-amber-950'
                      : 'border-stone-200 bg-stone-50 text-stone-700'
                  }`}
                >
                  <div className="font-bold">{w.message}</div>
                </div>
              ))}
            </div>

            <div className="flex justify-end gap-2 pt-2">
              {inspectCell.web_view_link && (
                <a
                  href={inspectCell.web_view_link}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-stone-50"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  前往試算表修正
                </a>
              )}
              {inspectCell.available && (
                <button
                  type="button"
                  onClick={() => {
                    handleDownloadCsv(inspectCell)
                    setInspectCell(null)
                  }}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-800"
                >
                  <Download className="h-3.5 w-3.5" />
                  仍然下載原格式 {exportFmt.toUpperCase()}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
