import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BarChart3,
  CalendarX2,
  CloudUpload,
  Download,
  Flame,
  Play,
  Plus,
  RefreshCw,
  Settings2,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { ForecastRule, ForecastShopResult } from '../types'

const WEEKDAY_COLS = [
  { key: 'mon', label: '一', full: 'Mon (星期一)' },
  { key: 'tue', label: '二', full: 'Tue (星期二)' },
  { key: 'wed', label: '三', full: 'Wed (星期三)' },
  { key: 'thu', label: '四', full: 'Thu (星期四)' },
  { key: 'fri', label: '五', full: 'Fri (星期五)' },
  { key: 'sat', label: '六', full: 'Sat (星期六)' },
  { key: 'sun', label: '日', full: 'Sun (星期日)' },
]

function ruleTypeLabel(t: ForecastRule['rule_type']) {
  if (t === 'combo_split') return '套裝拆件'
  if (t === 'name_merge') return '盒裝折算'
  return '後綴合併'
}

export function ForecastPage() {
  const qc = useQueryClient()
  const { data: meta } = useQuery({
    queryKey: ['forecast-meta'],
    queryFn: api.getForecastMeta,
  })

  const [selectedShops, setSelectedShops] = useState<string[]>(['JD'])
  const [category, setCategory] = useState<string>('BREAD')
  const [months, setMonths] = useState<{ year: number; month: number }[]>(() => {
    const now = new Date()
    const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1)
    return [{ year: prev.getFullYear(), month: prev.getMonth() + 1 }]
  })
  const [addYear, setAddYear] = useState<number>(() => new Date().getFullYear())
  const [addMonth, setAddMonth] = useState<number>(() => new Date().getMonth() + 1)

  const [excludeDates, setExcludeDates] = useState<string[]>([])
  const [excStart, setExcStart] = useState('')
  const [excEnd, setExcEnd] = useState('')

  const [bufferPct, setBufferPct] = useState<number>(10)
  const [sellOutBuffer, setSellOutBuffer] = useState<number>(15)
  const [forceRefresh, setForceRefresh] = useState<boolean>(false)
  const [showCompare, setShowCompare] = useState<boolean>(true)

  const [results, setResults] = useState<ForecastShopResult[]>([])
  const [activeShopTab, setActiveShopTab] = useState<string>('')
  const [activeDayTab, setActiveDayTab] = useState<string>('SUMMARY')
  const [searchTerm, setSearchTerm] = useState('')

  const [rulesOpen, setRulesOpen] = useState(false)
  const [newRuleType, setNewRuleType] = useState<'combo_split' | 'name_merge' | 'suffix_merge'>('combo_split')
  const [newRuleSource, setNewRuleSource] = useState('')
  const [newRuleTargets, setNewRuleTargets] = useState('')
  const [newRuleMult, setNewRuleMult] = useState('1')
  const [newRuleNote, setNewRuleNote] = useState('')

  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadShop, setUploadShop] = useState('JD')
  const [uploadYear, setUploadYear] = useState<number>(() => new Date().getFullYear())
  const [uploadMonth, setUploadMonth] = useState<number>(() => new Date().getMonth() + 1)
  const [statusMsg, setStatusMsg] = useState<string>('')

  const runMut = useMutation({
    mutationFn: api.runForecast,
    onSuccess: (res) => {
      setResults(res.results)
      if (res.results.length > 0) {
        setActiveShopTab(res.results[0].shop_code)
      }
      setActiveDayTab('SUMMARY')
      qc.invalidateQueries({ queryKey: ['forecast-meta'] })
      const syncErrs = (res.sync_results || [])
        .map((r) => (r.error ? String(r.error) : ''))
        .filter(Boolean)
      if (syncErrs.length > 0) {
        setStatusMsg(`部分月份未能由 Drive 同步：${syncErrs[0]}（如已有本地快取或 Excel 匯入則照常計算）`)
      } else {
        setStatusMsg('')
      }
    },
  })

  const saveRuleMut = useMutation({
    mutationFn: api.saveForecastRule,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['forecast-meta'] })
      setNewRuleSource('')
      setNewRuleTargets('')
      setNewRuleNote('')
    },
  })

  const deleteRuleMut = useMutation({
    mutationFn: api.deleteForecastRule,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['forecast-meta'] }),
  })

  const driveExportMut = useMutation({
    mutationFn: api.exportForecastToDrive,
    onSuccess: (res) => {
      setStatusMsg(`已儲存至 Google Drive：${res.file.name}`)
    },
  })

  const importMut = useMutation({
    mutationFn: api.importForecastXlsx,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['forecast-meta'] })
      setUploadOpen(false)
      setStatusMsg(
        `已成功匯入 ${res.imported.shop_code} ${res.imported.year}年${res.imported.month}月（共 ${res.imported.days_cached} 天快取）`,
      )
    },
  })

  const toggleShop = (code: string) => {
    setSelectedShops((prev) =>
      prev.includes(code) ? (prev.length > 1 ? prev.filter((s) => s !== code) : prev) : [...prev, code],
    )
  }

  const handleAddMonth = () => {
    if (months.some((m) => m.year === addYear && m.month === addMonth)) return
    setMonths((prev) => [...prev, { year: addYear, month: addMonth }])
  }

  const handleAddExclude = () => {
    if (!excStart) return
    const item = excEnd && excEnd !== excStart ? `${excStart} ~ ${excEnd}` : excStart
    if (!excludeDates.includes(item)) {
      setExcludeDates((prev) => [...prev, item])
    }
    setExcStart('')
    setExcEnd('')
  }

  const handleRun = () => {
    runMut.mutate({
      shops: selectedShops,
      category,
      months,
      exclude_dates: excludeDates,
      buffer_pct: bufferPct / 100,
      sell_out_buffer: sellOutBuffer / 100,
      sync_from_drive: true,
      force_refresh: forceRefresh,
      compare_production_sheet: true,
    })
  }

  const handleDownloadExcel = async (shopCode: string) => {
    try {
      const res = await fetch('/api/forecast/export-xlsx', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          shop_code: shopCode,
          category,
          months,
          exclude_dates: excludeDates,
          buffer_pct: bufferPct / 100,
          sell_out_buffer: sellOutBuffer / 100,
          save_to_drive: false,
        }),
      })
      if (!res.ok) throw new Error(await res.text())
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${shopCode}_Weekly_${category}_Production_Guide.xlsx`
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      setStatusMsg(`匯出 Excel 失敗：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const activeResult = results.find((r) => r.shop_code === activeShopTab) || results[0]
  const filteredSummary = (activeResult?.weekly_summary || []).filter((row) => {
    if (!searchTerm.trim()) return true
    const q = searchTerm.trim().toLowerCase()
    return row.product_id.toLowerCase().includes(q) || row.product_name.toLowerCase().includes(q)
  })

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-[0_2px_10px_rgba(28,25,23,0.03)]">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-amber-100/80 px-3 py-1 text-[11px] font-bold text-amber-900">
              <BarChart3 className="h-3.5 w-3.5" />
              升級版 prod_cal · 本地 SQLite 毫秒運算
            </div>
            <h1 className="mt-2 text-2xl font-bold tracking-tight text-stone-900">
              生產預測工作室
            </h1>
            <p className="mt-1 text-sm text-stone-500">
              零程式碼一鍵計算 5 店多月生產建議，內建組合拆件規則並即時對比現時《分店熟包落貨表》差異。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setUploadOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
            >
              <Upload className="h-3.5 w-3.5 text-amber-700" />
              匯入月報 Excel
            </button>
            <button
              type="button"
              onClick={() => setRulesOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
            >
              <Settings2 className="h-3.5 w-3.5 text-amber-700" />
              組合拆件規則 ({meta?.rules.length ?? 0})
            </button>
          </div>
        </div>
      </div>

      {/* Optional Excel Importer Drawer */}
      {uploadOpen && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50/40 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-stone-900">匯入本地月報 (.xlsx) 至 SQLite 銷售快取</h3>
            <button type="button" onClick={() => setUploadOpen(false)} className="text-stone-400 hover:text-stone-700">
              <X className="h-4 w-4" />
            </button>
          </div>
          <form
            className="flex flex-wrap items-end gap-3"
            onSubmit={(e) => {
              e.preventDefault()
              const form = e.currentTarget
              const fileInput = form.elements.namedItem('xlsxFile') as HTMLInputElement
              const file = fileInput?.files?.[0]
              if (!file) return
              const fd = new FormData()
              fd.append('shop_code', uploadShop)
              fd.append('category', category)
              fd.append('year', String(uploadYear))
              fd.append('month', String(uploadMonth))
              fd.append('file', file)
              importMut.mutate(fd)
            }}
          >
            <div>
              <label className="block text-[11px] font-semibold text-stone-500 mb-1">分店</label>
              <select
                value={uploadShop}
                onChange={(e) => setUploadShop(e.target.value)}
                className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold"
              >
                {(meta?.shops || []).map((s) => (
                  <option key={s.code} value={s.code}>
                    {s.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-stone-500 mb-1">年份</label>
              <input
                type="number"
                value={uploadYear}
                onChange={(e) => setUploadYear(Number(e.target.value))}
                className="w-24 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold tabular-nums"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-stone-500 mb-1">月份</label>
              <input
                type="number"
                min={1}
                max={12}
                value={uploadMonth}
                onChange={(e) => setUploadMonth(Number(e.target.value))}
                className="w-20 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold tabular-nums"
              />
            </div>
            <div className="flex-1 min-w-[200px]">
              <label className="block text-[11px] font-semibold text-stone-500 mb-1">選擇出貨表 .xlsx 檔案</label>
              <input name="xlsxFile" type="file" accept=".xlsx" required className="text-xs text-stone-700" />
            </div>
            <button
              type="submit"
              disabled={importMut.isPending}
              className="rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50"
            >
              {importMut.isPending ? '匯入中…' : '開始匯入'}
            </button>
          </form>
        </div>
      )}

      {/* Control Panel */}
      <div className="rounded-3xl border border-[#E7E1D8] bg-white p-6 space-y-5 shadow-[0_1px_4px_rgba(28,25,23,0.03)]">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Left: Shops + Category + Months */}
          <div className="space-y-4">
            <div>
              <div className="flex items-center justify-between mb-2">
                <label className="text-xs font-bold text-stone-700">1. 選擇分店</label>
                <button
                  type="button"
                  onClick={() => setSelectedShops(['TKS', 'JD', 'TW', 'HKU', 'WC'])}
                  className="text-[11px] font-semibold text-amber-700 hover:underline"
                >
                  全選 5 店
                </button>
              </div>
              <div className="flex flex-wrap gap-2">
                {(meta?.shops || [
                  { code: 'TKS', label: '太古 TKS' },
                  { code: 'JD', label: '佐敦 JD' },
                  { code: 'TW', label: '荃灣 TW' },
                  { code: 'HKU', label: '西環 HKU' },
                  { code: 'WC', label: '灣仔 WC' },
                ]).map((shop) => {
                  const active = selectedShops.includes(shop.code)
                  return (
                    <button
                      key={shop.code}
                      type="button"
                      onClick={() => toggleShop(shop.code)}
                      className={`rounded-xl border px-3.5 py-2 text-xs font-semibold transition-all ${
                        active
                          ? 'border-amber-600 bg-amber-50 text-amber-900 shadow-2xs'
                          : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
                      }`}
                    >
                      {shop.label}
                    </button>
                  )
                })}
              </div>
            </div>

            <div>
              <label className="block text-xs font-bold text-stone-700 mb-2">2. 產品類別</label>
              <div className="inline-flex rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] p-1">
                {[
                  { code: 'BREAD', label: '麵包 (BREAD)' },
                  { code: 'PASTRY', label: '甜品 (PASTRY)' },
                  { code: 'GROCERY', label: '雜貨 (GROCERY)' },
                ].map((cat) => (
                  <button
                    key={cat.code}
                    type="button"
                    onClick={() => setCategory(cat.code)}
                    className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                      category === cat.code
                        ? 'bg-white text-stone-900 shadow-xs'
                        : 'text-stone-500 hover:text-stone-800'
                    }`}
                  >
                    {cat.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label className="block text-xs font-bold text-stone-700 mb-2">3. 分析月份（可跨多月平均）</label>
              <div className="flex flex-wrap items-center gap-2 mb-2">
                {months.map((m) => (
                  <span
                    key={`${m.year}-${m.month}`}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#F3ECE1] px-3 py-1 text-xs font-bold text-stone-800 tabular-nums"
                  >
                    {m.year} 年 {m.month} 月
                    {months.length > 1 && (
                      <button
                        type="button"
                        onClick={() =>
                          setMonths((prev) => prev.filter((x) => !(x.year === m.year && x.month === m.month)))
                        }
                        className="text-stone-500 hover:text-rose-600"
                      >
                        <X className="h-3 w-3" />
                      </button>
                    )}
                  </span>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="number"
                  value={addYear}
                  onChange={(e) => setAddYear(Number(e.target.value))}
                  className="w-24 rounded-xl border border-[#E7E1D8] px-3 py-1.5 text-xs font-semibold tabular-nums"
                />
                <select
                  value={addMonth}
                  onChange={(e) => setAddMonth(Number(e.target.value))}
                  className="rounded-xl border border-[#E7E1D8] px-3 py-1.5 text-xs font-semibold"
                >
                  {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
                    <option key={m} value={m}>
                      {m} 月
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={handleAddMonth}
                  className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-stone-100"
                >
                  <Plus className="h-3.5 w-3.5" />
                  加入月份
                </button>
              </div>
            </div>
          </div>

          {/* Right: Exclusions + Buffers */}
          <div className="space-y-4">
            <div>
              <label className="block text-xs font-bold text-stone-700 mb-2 flex items-center gap-1.5">
                <CalendarX2 className="h-3.5 w-3.5 text-amber-700" />
                4. 排除異常日期 / 假期範圍（例如颱風、公眾假期）
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="date"
                  value={excStart}
                  onChange={(e) => setExcStart(e.target.value)}
                  className="rounded-xl border border-[#E7E1D8] px-3 py-1.5 text-xs font-semibold tabular-nums"
                />
                <span className="text-xs text-stone-400">至 (可選)</span>
                <input
                  type="date"
                  value={excEnd}
                  onChange={(e) => setExcEnd(e.target.value)}
                  className="rounded-xl border border-[#E7E1D8] px-3 py-1.5 text-xs font-semibold tabular-nums"
                />
                <button
                  type="button"
                  onClick={handleAddExclude}
                  disabled={!excStart}
                  className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-stone-100 disabled:opacity-40"
                >
                  加入排除
                </button>
              </div>
              {excludeDates.length > 0 && (
                <div className="flex flex-wrap gap-1.5 mt-2">
                  {excludeDates.map((d) => (
                    <span
                      key={d}
                      className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2.5 py-0.5 text-[11px] font-semibold text-rose-800 tabular-nums"
                    >
                      {d}
                      <button
                        type="button"
                        onClick={() => setExcludeDates((prev) => prev.filter((x) => x !== d))}
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5]/60 p-3.5">
                <div className="flex items-center justify-between text-xs font-semibold text-stone-700">
                  <span>一般緩衝值</span>
                  <span className="font-bold text-amber-800 tabular-nums">+{bufferPct}%</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={30}
                  step={1}
                  value={bufferPct}
                  onChange={(e) => setBufferPct(Number(e.target.value))}
                  className="mt-2 w-full accent-amber-700"
                />
              </div>

              <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5]/60 p-3.5">
                <div className="flex items-center justify-between text-xs font-semibold text-stone-700">
                  <span>完售積極緩衝</span>
                  <span className="font-bold text-orange-700 tabular-nums">+{sellOutBuffer}%</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={40}
                  step={1}
                  value={sellOutBuffer}
                  onChange={(e) => setSellOutBuffer(Number(e.target.value))}
                  className="mt-2 w-full accent-orange-600"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <label className="inline-flex items-center gap-2 text-xs text-stone-600 cursor-pointer">
                <input
                  type="checkbox"
                  checked={forceRefresh}
                  onChange={(e) => setForceRefresh(e.target.checked)}
                  className="rounded accent-amber-700"
                />
                強制從 Google Drive 重新抓最新數字
              </label>

              <button
                type="button"
                disabled={runMut.isPending}
                onClick={handleRun}
                className="inline-flex items-center gap-2 rounded-xl bg-amber-700 px-5 py-2.5 text-sm font-bold text-white shadow-xs hover:bg-amber-800 disabled:opacity-50 transition-colors"
              >
                {runMut.isPending ? (
                  <RefreshCw className="h-4 w-4 animate-spin" />
                ) : (
                  <Play className="h-4 w-4" />
                )}
                {runMut.isPending ? '計算中…' : '立即計算生產建議'}
              </button>
            </div>
          </div>
        </div>

        {statusMsg && (
          <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-2.5 text-xs font-medium text-amber-950">
            {statusMsg}
          </div>
        )}
      </div>

      {/* Results Area */}
      {activeResult && (
        <div className="rounded-3xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_4px_rgba(28,25,23,0.03)]">
          {/* Shop Tabs + Export Toolbar */}
          <div className="px-6 py-4 border-b border-[#E7E1D8] bg-[#FAF8F5]/70 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              {results.map((r) => (
                <button
                  key={r.shop_code}
                  type="button"
                  onClick={() => setActiveShopTab(r.shop_code)}
                  className={`rounded-xl px-3.5 py-2 text-xs font-bold transition-colors ${
                    activeResult.shop_code === r.shop_code
                      ? 'bg-stone-900 text-white'
                      : 'bg-white border border-[#E7E1D8] text-stone-600 hover:bg-stone-50'
                  }`}
                >
                  {r.shop_label} ({r.days_count} 天)
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {category === 'BREAD' && (
                <label className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={showCompare}
                    onChange={(e) => setShowCompare(e.target.checked)}
                    className="accent-amber-700"
                  />
                  對比現時落貨表差異
                </label>
              )}
              <button
                type="button"
                disabled={activeResult.days_count === 0}
                onClick={() => handleDownloadExcel(activeResult.shop_code)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-40"
              >
                <Download className="h-3.5 w-3.5" />
                匯出 Excel (.xlsx)
              </button>
              {meta?.drive_upload_ready && (
                <button
                  type="button"
                  disabled={activeResult.days_count === 0 || driveExportMut.isPending}
                  onClick={() =>
                    driveExportMut.mutate({
                      shop_code: activeResult.shop_code,
                      category,
                      months,
                      exclude_dates: excludeDates,
                      buffer_pct: bufferPct / 100,
                      sell_out_buffer: sellOutBuffer / 100,
                      save_to_drive: true,
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-40"
                >
                  <CloudUpload className="h-3.5 w-3.5" />
                  存至 Drive
                </button>
              )}
            </div>
          </div>

          {/* Sub-tabs: Weekly Summary vs Mon..Sun + Search */}
          <div className="px-6 py-3 border-b border-[#E7E1D8] flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setActiveDayTab('SUMMARY')}
                className={`rounded-lg px-3 py-1.5 text-xs font-bold ${
                  activeDayTab === 'SUMMARY'
                    ? 'bg-[#F3ECE1] text-stone-900'
                    : 'text-stone-500 hover:bg-stone-100'
                }`}
              >
                每週總表
              </button>
              {WEEKDAY_COLS.filter((w) => activeResult.weekdays[w.full]).map((w) => (
                <button
                  key={w.full}
                  type="button"
                  onClick={() => setActiveDayTab(w.full)}
                  className={`rounded-lg px-2.5 py-1.5 text-xs font-semibold ${
                    activeDayTab === w.full
                      ? 'bg-[#F3ECE1] text-stone-900'
                      : 'text-stone-500 hover:bg-stone-100'
                  }`}
                >
                  星期{w.label}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-3 text-xs text-stone-500">
              {activeResult.days_count > 0 && (
                <span className="tabular-nums">
                  有效樣本：{activeResult.date_min} ～ {activeResult.date_max}（共 {activeResult.days_count} 天）
                </span>
              )}
              <input
                type="text"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="篩選 SKU / 名稱…"
                className="rounded-xl border border-[#E7E1D8] px-3 py-1.5 text-xs text-stone-800 focus:outline-none focus:border-amber-500"
              />
            </div>
          </div>

          {activeResult.days_count === 0 ? (
            <div className="py-16 text-center text-sm text-stone-400">
              此月份與分店暫無有效銷售資料（請確認已分享出貨 Google Sheet 或按右上角「匯入月報 Excel」）。
            </div>
          ) : activeDayTab === 'SUMMARY' ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5]/60 text-stone-500 font-semibold">
                    <th className="py-3 px-4 w-24">SKU</th>
                    <th className="py-3 px-4 min-w-[170px]">項目</th>
                    {WEEKDAY_COLS.map((w) => (
                      <th key={w.key} className="py-3 px-3 text-center">
                        星期{w.label}
                      </th>
                    ))}
                    <th className="py-3 px-4 text-right">週總量</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E7E1D8]/60">
                  {filteredSummary.map((row) => (
                    <tr key={`${row.product_id}-${row.product_name}`} className="hover:bg-[#FAF8F5]/60">
                      <td className="py-2.5 px-4 font-mono font-semibold text-stone-600">
                        {row.product_id}
                      </td>
                      <td className="py-2.5 px-4 font-semibold text-stone-900">
                        <div className="flex items-center gap-1.5">
                          <span>{row.product_name}</span>
                          {row.sell_out_days_count >= 3 && (
                            <span
                              title={`一週有 ${row.sell_out_days_count} 天平均售罄，已套用 +${sellOutBuffer}% 積極緩衝`}
                              className="inline-flex items-center gap-0.5 rounded-full bg-orange-100 px-1.5 py-0.5 text-[10px] font-bold text-orange-800"
                            >
                              <Flame className="h-2.5 w-2.5" />
                              常完售
                            </span>
                          )}
                        </div>
                      </td>
                      {WEEKDAY_COLS.map((w) => {
                        const suggested = row.days[w.key] ?? 0
                        const delta = row.deltas?.[w.key]
                        return (
                          <td key={w.key} className="py-2.5 px-2 text-center tabular-nums">
                            <div className="font-bold text-stone-900">{suggested}</div>
                            {showCompare && delta !== null && delta !== undefined && delta !== 0 && (
                              <div
                                className={`text-[10px] font-bold ${
                                  delta > 0 ? 'text-amber-700' : 'text-sky-600'
                                }`}
                              >
                                {delta > 0 ? `+${delta}` : delta}
                              </div>
                            )}
                          </td>
                        )
                      })}
                      <td className="py-2.5 px-4 text-right font-bold text-stone-900 tabular-nums">
                        {row.weekly_total}
                        {showCompare && row.current_weekly_total !== null && (
                          <div className="text-[10px] font-normal text-stone-400">
                            現 {row.current_weekly_total}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5]/60 text-stone-500 font-semibold">
                    <th className="py-3 px-4">SKU</th>
                    <th className="py-3 px-4">項目</th>
                    <th className="py-3 px-4 text-right">每日總生產均值</th>
                    <th className="py-3 px-4 text-right">每日銷售均值</th>
                    <th className="py-3 px-4 text-right">完售率</th>
                    <th className="py-3 px-4 text-right">建議生產量</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E7E1D8]/60">
                  {(activeResult.weekdays[activeDayTab] || [])
                    .filter((row) => {
                      if (!searchTerm.trim()) return true
                      const q = searchTerm.trim().toLowerCase()
                      return (
                        row.product_id.toLowerCase().includes(q) ||
                        row.product_name.toLowerCase().includes(q)
                      )
                    })
                    .map((row) => (
                      <tr key={`${row.product_id}-${row.product_name}`} className="hover:bg-[#FAF8F5]/60">
                        <td className="py-2.5 px-4 font-mono font-semibold text-stone-600">
                          {row.product_id}
                        </td>
                        <td className="py-2.5 px-4 font-semibold text-stone-900">{row.product_name}</td>
                        <td className="py-2.5 px-4 text-right text-stone-600 tabular-nums">
                          {row.avg_available}{' '}
                          <span className="text-stone-400">({row.avg_available_raw})</span>
                        </td>
                        <td className="py-2.5 px-4 text-right text-stone-800 font-semibold tabular-nums">
                          {row.avg_sold}{' '}
                          <span className="text-stone-400 font-normal">({row.avg_sold_raw})</span>
                        </td>
                        <td className="py-2.5 px-4 text-right tabular-nums">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              row.is_sell_out
                                ? 'bg-orange-100 text-orange-800'
                                : 'bg-stone-100 text-stone-600'
                            }`}
                          >
                            {row.sell_out_rate}% ({row.sample_days}日)
                          </span>
                        </td>
                        <td className="py-2.5 px-4 text-right font-bold text-amber-800 text-sm tabular-nums">
                          {row.recommended}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Rules Manager Modal */}
      {rulesOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/40 backdrop-blur-xs p-4"
          onClick={() => setRulesOpen(false)}
        >
          <div
            className="w-full max-w-2xl max-h-[85vh] overflow-y-auto rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-stone-900">組合與拆件規則管理</h3>
                <p className="text-xs text-stone-500">
                  以後新增組合套裝或盒裝折算只需在此新增，無須修改 Python 程式碼。
                </p>
              </div>
              <button type="button" onClick={() => setRulesOpen(false)} className="text-stone-400 hover:text-stone-800">
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="divide-y divide-[#E7E1D8] rounded-2xl border border-[#E7E1D8] overflow-hidden">
              {(meta?.rules || []).map((rule) => (
                <div key={rule.id} className="flex items-center justify-between gap-3 px-4 py-3 bg-white text-xs">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="rounded-md bg-[#F3ECE1] px-2 py-0.5 text-[10px] font-bold text-stone-800">
                        {ruleTypeLabel(rule.rule_type)}
                      </span>
                      <span className="font-mono font-bold text-stone-900">{rule.source_match}</span>
                      {rule.target_skus.length > 0 && (
                        <span className="text-stone-500">
                          → <strong className="text-amber-800">{rule.target_skus.join(' + ')}</strong>
                          {rule.multiplier !== 1 && ` (×${rule.multiplier})`}
                        </span>
                      )}
                    </div>
                    {rule.note && <div className="text-[11px] text-stone-400 mt-0.5">{rule.note}</div>}
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={() =>
                        saveRuleMut.mutate({
                          rule_type: rule.rule_type,
                          source_match: rule.source_match,
                          target_skus: rule.target_skus,
                          multiplier: rule.multiplier,
                          enabled: !rule.enabled,
                          note: rule.note,
                        })
                      }
                      className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                        rule.enabled ? 'bg-emerald-50 text-emerald-700' : 'bg-stone-100 text-stone-400'
                      }`}
                    >
                      {rule.enabled ? '啟用中' : '已停用'}
                    </button>
                    <button
                      type="button"
                      onClick={() => deleteRuleMut.mutate(rule.id)}
                      className="p-1 text-stone-400 hover:text-rose-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>

            <form
              className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5] p-4 space-y-3"
              onSubmit={(e) => {
                e.preventDefault()
                if (!newRuleSource.trim()) return
                saveRuleMut.mutate({
                  rule_type: newRuleType,
                  source_match: newRuleSource.trim(),
                  target_skus: newRuleTargets
                    .split(/[,，\s]+/)
                    .map((s) => s.trim())
                    .filter(Boolean),
                  multiplier: Number(newRuleMult) || 1,
                  enabled: true,
                  note: newRuleNote.trim(),
                })
              }}
            >
              <div className="text-xs font-bold text-stone-800">新增規則</div>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                <select
                  value={newRuleType}
                  onChange={(e) =>
                    setNewRuleType(e.target.value as 'combo_split' | 'name_merge' | 'suffix_merge')
                  }
                  className="rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs"
                >
                  <option value="combo_split">套裝拆件 (SKU)</option>
                  <option value="name_merge">盒裝折算 (名稱)</option>
                  <option value="suffix_merge">後綴合併</option>
                </select>
                <input
                  value={newRuleSource}
                  onChange={(e) => setNewRuleSource(e.target.value)}
                  placeholder="來源 SKU / 名稱 (例: CB07)"
                  className="rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs"
                />
                <input
                  value={newRuleTargets}
                  onChange={(e) => setNewRuleTargets(e.target.value)}
                  placeholder="目標 SKU (逗號分隔, 例: C021,C032)"
                  className="rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs sm:col-span-2"
                />
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="number"
                  step="0.5"
                  value={newRuleMult}
                  onChange={(e) => setNewRuleMult(e.target.value)}
                  placeholder="倍率"
                  className="w-20 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs tabular-nums"
                />
                <input
                  value={newRuleNote}
                  onChange={(e) => setNewRuleNote(e.target.value)}
                  placeholder="備註說明"
                  className="flex-1 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs"
                />
                <button
                  type="submit"
                  className="rounded-xl bg-amber-700 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-800"
                >
                  新增規則
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
