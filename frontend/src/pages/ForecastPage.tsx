import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BarChart3,
  CalendarX2,
  ChevronDown,
  ChevronUp,
  CloudUpload,
  Download,
  Flame,
  Play,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../api'
import { EmptyState, PageHeader, useToast } from '../components/ui'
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

const CATEGORY_LABELS: Record<string, string> = {
  BREAD: '麵包',
  PASTRY: '甜品',
  GROCERY: '雜貨',
}

function ruleTypeLabel(t: ForecastRule['rule_type']) {
  if (t === 'combo_split') return '套裝拆件'
  if (t === 'name_merge') return '盒裝折算'
  return '後綴合併'
}

export function ForecastPage() {
  const qc = useQueryClient()
  const toast = useToast()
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
  const [controlsOpen, setControlsOpen] = useState<boolean>(true)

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

  useEffect(() => {
    if (!rulesOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setRulesOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [rulesOpen])

  const runMut = useMutation({
    mutationFn: api.runForecast,
    onSuccess: (res) => {
      setResults(res.results)
      if (res.results.length > 0) {
        setActiveShopTab(res.results[0].shop_code)
        setControlsOpen(false)
      }
      setActiveDayTab('SUMMARY')
      qc.invalidateQueries({ queryKey: ['forecast-meta'] })
      const syncErrs = (res.sync_results || [])
        .map((r) => (r.error ? String(r.error) : ''))
        .filter(Boolean)
      if (syncErrs.length > 0) {
        toast.info(`部分月份未能由 Drive 同步：${syncErrs[0]}（已改用本地快取計算）`)
      } else {
        toast.success(`已完成 ${res.results.length} 間分店的生產建議計算`)
      }
    },
    onError: (err) => toast.error(`計算失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const saveRuleMut = useMutation({
    mutationFn: api.saveForecastRule,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['forecast-meta'] })
      setNewRuleSource('')
      setNewRuleTargets('')
      setNewRuleNote('')
      toast.success('已儲存組合拆件規則')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  })

  const deleteRuleMut = useMutation({
    mutationFn: api.deleteForecastRule,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['forecast-meta'] })
      toast.info('已移除預測規則')
    },
  })

  const driveExportMut = useMutation({
    mutationFn: api.exportForecastToDrive,
    onSuccess: (res) => {
      toast.success(`已儲存至 Google Drive：${res.file.name}`)
    },
    onError: (err) => toast.error(`上傳至 Drive 失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const importMut = useMutation({
    mutationFn: api.importForecastXlsx,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['forecast-meta'] })
      setUploadOpen(false)
      toast.success(
        `已匯入 ${res.imported.shop_code} ${res.imported.year}年${res.imported.month}月（共 ${res.imported.days_cached} 天）`,
      )
    },
    onError: (err) => toast.error(`匯入 Excel 失敗：${err instanceof Error ? err.message : String(err)}`),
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
      toast.success(`已下載 ${shopCode} 生產預測表 (.xlsx)`)
    } catch (err) {
      toast.error(`匯出 Excel 失敗：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const activeResult = results.find((r) => r.shop_code === activeShopTab) || results[0]
  const filteredSummary = (activeResult?.weekly_summary || []).filter((row) => {
    if (!searchTerm.trim()) return true
    const q = searchTerm.trim().toLowerCase()
    return row.product_id.toLowerCase().includes(q) || row.product_name.toLowerCase().includes(q)
  })

  const monthsLabel = months.map((m) => `${m.year}/${m.month}`).join('、')

  return (
    <div className="space-y-5">
      {/* Compact Editorial Header */}
      <PageHeader
        title="生產預測工作室"
        subtitle="一鍵計算 5 店多月每週生產建議，自動套用組合拆件規則並對比現時落貨表差異"
        actions={
          <>
            <button
              type="button"
              onClick={() => setUploadOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
            >
              <Upload className="h-3.5 w-3.5 text-amber-700" />
              匯入月報 Excel
            </button>
            <button
              type="button"
              onClick={() => setRulesOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors tabular-nums"
            >
              <Settings2 className="h-3.5 w-3.5 text-amber-700" />
              組合拆件規則 ({meta?.rules.length ?? 0})
            </button>
          </>
        }
      />

      {/* Optional Excel Importer Panel */}
      {uploadOpen && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50/45 p-4 sm:p-5 space-y-3 animate-fade-in">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-stone-900">匯入本地月報 (.xlsx) 至銷售快取</h3>
            <button
              type="button"
              onClick={() => setUploadOpen(false)}
              className="rounded-lg p-1 text-stone-400 hover:text-stone-700"
            >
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
                className="no-spinner w-24 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold tabular-nums"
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
                className="no-spinner w-20 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold tabular-nums"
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

      {/* Collapsible Parameter Control Panel */}
      <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
        {/* Compact Summary Header (always visible) */}
        <div className="px-5 py-3 bg-[#FAF8F5]/80 flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => setControlsOpen((v) => !v)}
            className="flex flex-wrap items-center gap-2 text-left text-xs font-semibold text-stone-700 hover:text-stone-900"
          >
            <span className="font-bold text-stone-900">預測參數設定</span>
            <span className="text-stone-300">·</span>
            <span className="tabular-nums text-stone-600">
              {selectedShops.join(' / ')} · {CATEGORY_LABELS[category] || category} · {monthsLabel} · 緩衝 +{bufferPct}% / 完售 +{sellOutBuffer}%
              {excludeDates.length > 0 ? ` · 排除 ${excludeDates.length} 項` : ''}
            </span>
            {controlsOpen ? (
              <ChevronUp className="h-4 w-4 text-stone-400" />
            ) : (
              <ChevronDown className="h-4 w-4 text-stone-400" />
            )}
          </button>

          {!controlsOpen && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setControlsOpen(true)}
                className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
              >
                調整參數
              </button>
              <button
                type="button"
                disabled={runMut.isPending}
                onClick={handleRun}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${runMut.isPending ? 'animate-spin' : ''}`} />
                重新計算
              </button>
            </div>
          )}
        </div>

        {controlsOpen && (
          <div className="p-5 sm:p-6 border-t border-[#E7E1D8]/80 grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Left: Shops + Category + Months */}
            <div className="space-y-4">
              <div>
                <div className="flex items-center justify-between mb-2">
                  <label className="text-xs font-bold text-stone-700">1. 選擇分店</label>
                  <button
                    type="button"
                    onClick={() => setSelectedShops(['TKS', 'JD', 'TW', 'HKU', 'WC'])}
                    className="text-[11px] font-semibold text-amber-800 hover:underline"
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
                    { code: 'BREAD', label: '麵包' },
                    { code: 'PASTRY', label: '甜品' },
                    { code: 'GROCERY', label: '雜貨' },
                  ].map((cat) => (
                    <button
                      key={cat.code}
                      type="button"
                      onClick={() => setCategory(cat.code)}
                      className={`rounded-lg px-4 py-1.5 text-xs font-semibold transition-colors ${
                        category === cat.code
                          ? 'bg-white text-stone-900 shadow-2xs'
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
                      className="inline-flex items-center gap-1.5 rounded-full bg-[#F2EADF] px-3 py-1 text-xs font-bold text-stone-800 tabular-nums"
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
                    className="no-spinner w-24 rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold tabular-nums focus:bg-white focus:border-amber-500 focus:outline-none"
                  />
                  <select
                    value={addMonth}
                    onChange={(e) => setAddMonth(Number(e.target.value))}
                    className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold focus:bg-white focus:border-amber-500 focus:outline-none"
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
                    className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    加入月份
                  </button>
                </div>
              </div>
            </div>

            {/* Right: Exclusions + Buffers + Run */}
            <div className="space-y-4">
              <div>
                <label className="text-xs font-bold text-stone-700 mb-2 flex items-center gap-1.5">
                  <CalendarX2 className="h-3.5 w-3.5 text-amber-700" />
                  4. 排除異常日期 / 假期範圍（例如颱風、公眾假期）
                </label>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="date"
                    value={excStart}
                    onChange={(e) => setExcStart(e.target.value)}
                    className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold tabular-nums focus:bg-white focus:border-amber-500 focus:outline-none"
                  />
                  <span className="text-xs text-stone-400">至（選填）</span>
                  <input
                    type="date"
                    value={excEnd}
                    onChange={(e) => setExcEnd(e.target.value)}
                    className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold tabular-nums focus:bg-white focus:border-amber-500 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={handleAddExclude}
                    disabled={!excStart}
                    className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-40"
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

              <div className="grid grid-cols-2 gap-3.5">
                <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5]/75 p-3.5">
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

                <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5]/75 p-3.5">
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
                  強制從 Google Drive 重新抓取最新數字
                </label>

                <button
                  type="button"
                  disabled={runMut.isPending}
                  onClick={handleRun}
                  className="inline-flex items-center gap-2 rounded-xl bg-amber-700 px-5 py-2.5 text-xs sm:text-sm font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-50 transition-colors"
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
        )}
      </div>

      {/* Results Area */}
      {!activeResult ? (
        <EmptyState
          icon={<BarChart3 className="h-5 w-5" />}
          title="選擇分店與月份後，按「立即計算生產建議」"
          description="系統會自動結合過往日均銷量、完售情況與組合拆件規則，生成每週 7 日生產建議並對比現時落貨表。"
        />
      ) : (
        <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          {/* Shop Tabs + Export Toolbar */}
          <div className="px-5 py-3.5 border-b border-[#E7E1D8] bg-[#FAF8F5]/75 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap items-center gap-1.5">
              {results.map((r) => (
                <button
                  key={r.shop_code}
                  type="button"
                  onClick={() => setActiveShopTab(r.shop_code)}
                  className={`rounded-xl px-3.5 py-1.5 text-xs font-semibold transition-colors tabular-nums ${
                    activeResult.shop_code === r.shop_code
                      ? 'bg-stone-900 text-white'
                      : 'bg-white border border-[#E7E1D8] text-stone-600 hover:bg-[#F2EADF]'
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
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:border-amber-300 hover:bg-[#FAF8F5] disabled:opacity-40 transition-colors"
                >
                  <CloudUpload className="h-3.5 w-3.5 text-amber-700" />
                  存至 Drive
                </button>
              )}
              <button
                type="button"
                disabled={activeResult.days_count === 0}
                onClick={() => handleDownloadExcel(activeResult.shop_code)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-40 shadow-xs transition-colors"
              >
                <Download className="h-3.5 w-3.5" />
                匯出 Excel (.xlsx)
              </button>
            </div>
          </div>

          {/* Sub-tabs: Weekly Summary vs Mon..Sun + Legend + Search */}
          <div className="px-5 py-3 border-b border-[#E7E1D8] flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1">
              <button
                type="button"
                onClick={() => setActiveDayTab('SUMMARY')}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                  activeDayTab === 'SUMMARY'
                    ? 'bg-[#F2EADF] text-stone-900'
                    : 'text-stone-500 hover:bg-[#FAF8F5]'
                }`}
              >
                每週總表
              </button>
              {WEEKDAY_COLS.filter((w) => activeResult.weekdays[w.full]).map((w) => (
                <button
                  key={w.full}
                  type="button"
                  onClick={() => setActiveDayTab(w.full)}
                  className={`rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                    activeDayTab === w.full
                      ? 'bg-[#F2EADF] text-stone-900'
                      : 'text-stone-500 hover:bg-[#FAF8F5]'
                  }`}
                >
                  星期{w.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-3 text-xs text-stone-500">
              {activeDayTab === 'SUMMARY' && category === 'BREAD' && showCompare && (
                <div className="inline-flex items-center gap-2 text-[11px]">
                  <span className="font-semibold text-amber-700">+N 建議加量</span>
                  <span className="text-stone-300">/</span>
                  <span className="font-semibold text-sky-600">-N 建議減量</span>
                </div>
              )}
              {activeResult.days_count > 0 && (
                <span className="tabular-nums text-[11px] text-stone-400">
                  樣本：{activeResult.date_min} ～ {activeResult.date_max}（{activeResult.days_count} 天）
                </span>
              )}
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-stone-400" />
                <input
                  type="text"
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  placeholder="篩選 SKU / 名稱…"
                  className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] pl-8 pr-3 py-1.5 text-xs text-stone-800 focus:bg-white focus:outline-none focus:border-amber-500"
                />
              </div>
            </div>
          </div>

          {activeResult.days_count === 0 ? (
            <div className="p-6">
              <EmptyState
                icon={<BarChart3 className="h-5 w-5" />}
                title="此月份與分店暫無有效銷售資料"
                description="請確認出貨 Google Sheet 權限，或按右上角「匯入月報 Excel」手動匯入。"
                className="border-0 bg-transparent"
              />
            </div>
          ) : activeDayTab === 'SUMMARY' ? (
            <div className="max-h-[62vh] overflow-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="sticky top-0 z-20">
                  <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5] text-stone-500 font-semibold">
                    <th className="sticky left-0 z-30 bg-[#FAF8F5] py-3 px-4 w-24">SKU</th>
                    <th className="sticky left-24 z-30 bg-[#FAF8F5] py-3 px-4 min-w-[175px] border-r border-[#E7E1D8]/70">
                      項目
                    </th>
                    {WEEKDAY_COLS.map((w) => (
                      <th key={w.key} className="py-3 px-3 text-center min-w-[64px]">
                        星期{w.label}
                      </th>
                    ))}
                    <th className="py-3 px-4 text-right min-w-[76px]">週總量</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E7E1D8]/60">
                  {filteredSummary.map((row) => (
                    <tr key={`${row.product_id}-${row.product_name}`} className="group hover:bg-[#FAF8F5]">
                      <td className="sticky left-0 z-10 bg-white group-hover:bg-[#FAF8F5] py-2.5 px-4 font-mono font-semibold text-stone-600">
                        {row.product_id}
                      </td>
                      <td className="sticky left-24 z-10 bg-white group-hover:bg-[#FAF8F5] py-2.5 px-4 font-semibold text-stone-900 border-r border-[#E7E1D8]/70">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate max-w-[165px]">{row.product_name}</span>
                          {row.sell_out_days_count >= 3 && (
                            <span
                              title={`一週有 ${row.sell_out_days_count} 天平均售罄，已套用 +${sellOutBuffer}% 積極緩衝`}
                              className="inline-flex shrink-0 items-center gap-0.5 rounded-full bg-orange-100 px-1.5 py-0.5 text-[10px] font-bold text-orange-800"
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
            <div className="max-h-[62vh] overflow-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="sticky top-0 z-10">
                  <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5] text-stone-500 font-semibold">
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
                      <tr key={`${row.product_id}-${row.product_name}`} className="hover:bg-[#FAF8F5]">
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

      {/* Rules Manager Modal (Esc closable) */}
      {rulesOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/35 backdrop-blur-[2px] p-4 animate-fade-in"
          onClick={() => setRulesOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="組合與拆件規則管理"
            className="w-full max-w-2xl max-h-[85vh] overflow-y-auto rounded-2xl border border-[#E7E1D8] bg-white p-5 sm:p-6 shadow-2xl space-y-4 animate-scale-in"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-base font-bold text-stone-900">組合與拆件規則管理</h3>
                <p className="text-xs text-stone-500 mt-0.5">
                  新增組合套裝或盒裝折算規則後，計算預測時會自動套用。
                </p>
              </div>
              <button
                type="button"
                onClick={() => setRulesOpen(false)}
                aria-label="關閉 (Esc)"
                className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="divide-y divide-[#E7E1D8] rounded-2xl border border-[#E7E1D8] overflow-hidden">
              {(meta?.rules || []).map((rule) => (
                <div key={rule.id} className="flex items-center justify-between gap-3 px-4 py-3 bg-white text-xs">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-md bg-[#F2EADF] px-2 py-0.5 text-[10px] font-bold text-stone-800">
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
                      aria-label="刪除規則"
                      className="rounded-lg p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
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
                  placeholder="目標 SKU（逗號分隔，例：C021,C032）"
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
                  className="no-spinner w-20 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs tabular-nums"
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
