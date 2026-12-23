import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CloudRain,
  ExternalLink,
  History,
  Keyboard,
  Layers,
  Loader2,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  ShieldCheck,
  Sparkles,
  Sun,
  X,
} from 'lucide-react'
import { api } from '../api'
import { SpecialProductionTab } from '../components/SpecialProductionTab'
import { PageHeader, useToast } from '../components/ui'
import type { DoughImpactRow, ProductionCellEditDiff } from '../types'
import {
  handleExcelGridKeyDown,
  parseExcelClipboardBlock,
  sanitizeGridNumericInput,
} from '../utils/excelGridNav'

type ViewMode = 'shop' | 'special' | 'next_week' | 'product' | 'baked' | 'mentaiko'

const WEEKDAY_KEYS = [
  { key: 'mon', label: '一' },
  { key: 'tue', label: '二' },
  { key: 'wed', label: '三' },
  { key: 'thu', label: '四' },
  { key: 'fri', label: '五' },
  { key: 'sat', label: '六' },
  { key: 'sun', label: '日/假' },
]

// Official Hong Kong General Holidays (2025-2027) -> automatically use 日/假 (sun) qty
const HK_PUBLIC_HOLIDAYS: Record<string, string> = {
  '2025-12-25': '聖誕節',
  '2025-12-26': '拆禮物日',
  '2026-01-01': '元旦',
  '2026-02-17': '年初一',
  '2026-02-18': '年初二',
  '2026-02-19': '年初三',
  '2026-04-03': '耶穌受難節',
  '2026-04-04': '受難節翌日',
  '2026-04-06': '清明節翌日',
  '2026-04-07': '復活節翌日',
  '2026-05-01': '勞動節',
  '2026-05-25': '佛誕翌日',
  '2026-06-19': '端午節',
  '2026-07-01': '特區成立紀念日',
  '2026-09-26': '中秋節翌日',
  '2026-10-01': '國慶日',
  '2026-10-19': '重陽節翌日',
  '2026-12-25': '聖誕節',
  '2026-12-26': '拆禮物日',
  '2027-01-01': '元旦',
  '2027-02-06': '年初一',
  '2027-02-08': '年初三',
  '2027-02-09': '年初四',
  '2027-03-26': '耶穌受難節',
  '2027-03-27': '受難節翌日',
  '2027-03-29': '復活節星期一',
  '2027-04-05': '清明節',
  '2027-05-01': '勞動節',
  '2027-05-13': '佛誕',
  '2027-06-09': '端午節',
  '2027-07-01': '特區成立紀念日',
  '2027-09-16': '中秋節翌日',
  '2027-10-01': '國慶日',
  '2027-10-08': '重陽節',
  '2027-12-25': '聖誕節',
  '2027-12-27': '聖誕節後首日',
}

function getHkMondayForOffset(weekOffset: number): Date {
  // Compute current Hong Kong calendar date safely regardless of browser timezone
  const hkStr = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Hong_Kong',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())
  const [y, m, d] = hkStr.split('-').map(Number)
  const base = new Date(Date.UTC(y, m - 1, d))
  const dow = base.getUTCDay() // 0=Sun..6=Sat
  const diffToMon = dow === 0 ? -6 : 1 - dow
  base.setUTCDate(base.getUTCDate() + diffToMon + weekOffset * 7)
  return base
}

function formatUtcIso(dt: Date): string {
  const y = dt.getUTCFullYear()
  const m = String(dt.getUTCMonth() + 1).padStart(2, '0')
  const d = String(dt.getUTCDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function getTemplateKeyForDate(
  dowIdx: number, // 0=Mon..6=Sun
  isHoliday: boolean,
  isRain: boolean,
): { colKey: string; badge: string } {
  if (dowIdx === 6 || isHoliday) {
    return isRain
      ? { colKey: 'rain_sun', badge: '週日大雨' }
      : { colKey: 'sun', badge: isHoliday ? '紅日(日/假)' : '日/假' }
  }
  if (dowIdx === 5) {
    return isRain ? { colKey: 'rain_sat', badge: '週六大雨' } : { colKey: 'sat', badge: '星期六' }
  }
  const wkKeys = ['mon', 'tue', 'wed', 'thu', 'fri']
  const wkLabels = ['一', '二', '三', '四', '五']
  return isRain
    ? { colKey: 'rain_wkday', badge: '平日大雨' }
    : { colKey: wkKeys[dowIdx], badge: `星期${wkLabels[dowIdx]}` }
}

export function ProductionQtyPage({ sourceLabel = '管理層' }: { sourceLabel?: string }) {
  const qc = useQueryClient()
  const toast = useToast()
  const [viewMode, setViewMode] = useState<ViewMode>('shop')
  const [activeShop, setActiveShop] = useState<string>('WC')
  const [showRainCols, setShowRainCols] = useState<boolean>(false)
  const [searchTerm, setSearchTerm] = useState<string>('')
  const [selectedProductSku, setSelectedProductSku] = useState<string>('A001')
  const [previewWeekOffset, setPreviewWeekOffset] = useState<number>(1) // default: Next Week
  const [previewShopScope, setPreviewShopScope] = useState<string>('ALL')
  const [rainDates, setRainDates] = useState<Record<string, boolean>>({})

  // Pending inline cell edits: key = `${sheet_tab}!${cell_a1}` -> value
  const [pendingMap, setPendingMap] = useState<
    Record<string, { sheet_tab: string; cell_a1: string; new_value: string }>
  >({})

  // Natural-language management instruction input
  const [instructionText, setInstructionText] = useState('')
  const [confirmModal, setConfirmModal] = useState<{
    engine?: string
    note: string
    edits: ProductionCellEditDiff[]
    doughImpacts: DoughImpactRow[]
    warnings: string[]
  } | null>(null)

  const [historyOpen, setHistoryOpen] = useState(false)

  useEffect(() => {
    if (!confirmModal && !historyOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (confirmModal) setConfirmModal(null)
        else if (historyOpen) setHistoryOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [confirmModal, historyOpen])

  const { data: sheet, isLoading, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['production-qty-sheet'],
    queryFn: () => api.getProductionSheet(false),
  })

  const { data: auditData } = useQuery({
    queryKey: ['production-qty-audit'],
    queryFn: api.listProductionAudit,
    enabled: historyOpen,
  })

  const parseMut = useMutation({
    mutationFn: () => api.parseMomInstruction(instructionText, activeShop),
    onSuccess: (res) => {
      setConfirmModal({
        engine: res.engine,
        note: instructionText.trim(),
        edits: res.edits,
        doughImpacts: res.dough_impacts,
        warnings: res.warnings,
      })
    },
    onError: (err) => {
      toast.error(`解析失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const previewMut = useMutation({
    mutationFn: () =>
      api.previewProductionEdits(
        Object.values(pendingMap).map((p) => ({
          sheet_tab: p.sheet_tab,
          cell_a1: p.cell_a1,
          new_value: p.new_value === '' ? null : Number(p.new_value),
        })),
      ),
    onSuccess: (res) => {
      setConfirmModal({
        engine: 'manual',
        note: '手動調整落貨表',
        edits: res.edits,
        doughImpacts: res.dough_impacts,
        warnings: res.errors,
      })
    },
    onError: (err) => {
      toast.error(`預覽失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const applyMut = useMutation({
    mutationFn: (payload: { edits: ProductionCellEditDiff[]; note: string }) =>
      api.applyProductionEdits(
        payload.edits.map((e) => ({
          sheet_tab: e.sheet_tab,
          cell_a1: e.cell_a1,
          new_value: e.new_value,
          reason: e.reason,
        })),
        payload.note,
      ),
    onSuccess: (res) => {
      setConfirmModal(null)
      setPendingMap({})
      setInstructionText('')
      toast.success(`已安全更新 ${res.updated_cells} 個儲存格（隨時可在修改紀錄一鍵還原）`)
      qc.invalidateQueries({ queryKey: ['production-qty-sheet'] })
      qc.invalidateQueries({ queryKey: ['production-qty-audit'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
    onError: (err) => {
      toast.error(`寫入失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const undoMut = useMutation({
    mutationFn: api.undoProductionBatch,
    onSuccess: (res) => {
      toast.success(`已還原批次 #${res.batch_id}（恢復 ${res.restored_cells} 個儲存格）`)
      qc.invalidateQueries({ queryKey: ['production-qty-sheet'] })
      qc.invalidateQueries({ queryKey: ['production-qty-audit'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
    onError: (err) => {
      toast.error(`還原失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const handleCellChange = (sheetTab: string, cellA1: string, origVal: number | null, nextRaw: string) => {
    const key = `${sheetTab}!${cellA1}`
    const origStr = origVal === null || origVal === undefined ? '' : String(origVal)
    if (nextRaw.trim() === origStr) {
      setPendingMap((prev) => {
        const copy = { ...prev }
        delete copy[key]
        return copy
      })
      return
    }
    setPendingMap((prev) => ({
      ...prev,
      [key]: { sheet_tab: sheetTab, cell_a1: cellA1, new_value: nextRaw.trim() },
    }))
  }

  const nextWeekPreview = useMemo(() => {
    const monday = getHkMondayForOffset(previewWeekOffset)
    const dayLabels = ['一', '二', '三', '四', '五', '六', '日']
    const days = Array.from({ length: 7 }, (_, i) => {
      const dt = new Date(monday.getTime())
      dt.setUTCDate(dt.getUTCDate() + i)
      const iso = formatUtcIso(dt)
      const holiday = HK_PUBLIC_HOLIDAYS[iso] || ''
      const isRain = Boolean(rainDates[iso])
      const tpl = getTemplateKeyForDate(i, Boolean(holiday), isRain)
      return {
        iso,
        shortDate: `${dt.getUTCMonth() + 1}/${dt.getUTCDate()}`,
        dowLabel: dayLabels[i],
        holiday,
        isRain,
        colKey: tpl.colKey,
        badge: tpl.badge,
      }
    })

    if (!sheet) {
      return { days, rows: [], doughRows: [], dayTotals: Array(7).fill(0) as number[], grandTotal: 0 }
    }

    const targetShops = previewShopScope === 'ALL' ? sheet.shop_order : [previewShopScope]
    const rowMap = new Map<
      string,
      { key: string; sku: string; name: string; dough: string; qtys: number[]; total: number }
    >()
    const doughMap = new Map<string, { dough: string; qtys: number[]; total: number }>()
    const dayTotals = [0, 0, 0, 0, 0, 0, 0]

    for (const sc of targetShops) {
      const sdata = sheet.shops[sc]
      if (!sdata) continue
      for (const prod of sdata.products) {
        const key = prod.sku || prod.name
        let entry = rowMap.get(key)
        if (!entry) {
          entry = {
            key,
            sku: prod.sku,
            name: prod.name,
            dough: prod.dough_name || '其他',
            qtys: [0, 0, 0, 0, 0, 0, 0],
            total: 0,
          }
          rowMap.set(key, entry)
        }
        const doughKey = prod.dough_name || '其他'
        let dEntry = doughMap.get(doughKey)
        if (!dEntry) {
          dEntry = { dough: doughKey, qtys: [0, 0, 0, 0, 0, 0, 0], total: 0 }
          doughMap.set(doughKey, dEntry)
        }

        days.forEach((d, idx) => {
          const cell = prod.cells[d.colKey]
          let val: number | null = null
          if (cell) {
            const pKey = `${sc}!${cell.a1}`
            const pending = pendingMap[pKey]
            if (pending !== undefined) {
              val = pending.new_value === '' ? null : Number(pending.new_value)
            } else {
              val = cell.value
            }
          }
          // Fallback to non-rain column if rain column is empty/inactive for this item
          if ((val === null || Number.isNaN(val)) && d.isRain) {
            const fallbackKey = d.colKey === 'rain_sun' ? 'sun' : d.colKey === 'rain_sat' ? 'sat' : ['mon', 'tue', 'wed', 'thu', 'fri'][idx]
            const fbCell = prod.cells[fallbackKey]
            val = fbCell?.value ?? null
          }
          if (val !== null && !Number.isNaN(val) && val > 0) {
            entry!.qtys[idx] += val
            entry!.total += val
            dEntry!.qtys[idx] += val
            dEntry!.total += val
            dayTotals[idx] += val
          }
        })
      }
    }

    const q = searchTerm.trim().toLowerCase()
    const rows = Array.from(rowMap.values()).filter(
      (r) =>
        r.total > 0 &&
        (!q ||
          r.sku.toLowerCase().includes(q) ||
          r.name.toLowerCase().includes(q) ||
          r.dough.toLowerCase().includes(q)),
    )
    const doughRows = Array.from(doughMap.values()).filter((d) => d.total > 0)
    const grandTotal = dayTotals.reduce((a, b) => a + b, 0)
    return { days, rows, doughRows, dayTotals, grandTotal }
  }, [sheet, previewWeekOffset, previewShopScope, rainDates, pendingMap, searchTerm])

  const pendingCount = Object.keys(pendingMap).length

  const allProducts = useMemo(() => {
    if (!sheet) return []
    const seen = new Map<string, { sku: string; name: string; dough: string }>()
    for (const sc of sheet.shop_order) {
      for (const p of sheet.shops[sc]?.products || []) {
        if (p.sku && !seen.has(p.sku)) {
          seen.set(p.sku, { sku: p.sku, name: p.name, dough: p.dough_name })
        }
      }
    }
    return Array.from(seen.values())
  }, [sheet])

  const activeShopData = sheet?.shops[activeShop]
  const visibleColumns = (activeShopData?.columns || []).filter(
    (c) => c.active && (!c.is_rain || showRainCols),
  )

  const filteredShopProducts = (activeShopData?.products || []).filter((p) => {
    if (!searchTerm.trim()) return true
    const q = searchTerm.trim().toLowerCase()
    return (
      p.sku.toLowerCase().includes(q) ||
      p.name.toLowerCase().includes(q) ||
      p.dough_name.toLowerCase().includes(q)
    )
  })

  return (
    <div className="space-y-5 pb-10">
      {/* Compact Editorial Header */}
      <PageHeader
        title="分店熟包落貨表管理"
        subtitle={`貼上${sourceLabel}指示或直接調整表格，寫入前即時預覽麵團總量變動並支援一鍵還原`}
        meta={
          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
            <ShieldCheck className="h-3.5 w-3.5" />
            公式欄位已自動鎖定保護
          </span>
        }
        actions={
          <>
            <button
              type="button"
              onClick={() => setHistoryOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
            >
              <History className="h-3.5 w-3.5 text-amber-700" />
              修改紀錄 / 還原
            </button>
            <button
              type="button"
              onClick={async () => {
                await api.getProductionSheet(true)
                refetch()
                toast.info('已重新載入最新落貨表資料')
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
            >
              <RefreshCw className={`h-3.5 w-3.5 text-amber-700 ${isFetching ? 'animate-spin' : ''}`} />
              重新載入
            </button>
            {sheet?.sheet_url && (
              <a
                href={sheet.sheet_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
              >
                開啟原表
                <ExternalLink className="h-3.5 w-3.5 text-stone-400" />
              </a>
            )}
          </>
        }
      />

      {/* Compact AI Management Instruction Bar */}
      <div className="rounded-2xl border border-amber-200/90 bg-gradient-to-r from-white via-amber-50/35 to-amber-50/60 p-4 shadow-[0_1px_2px_rgba(180,83,9,0.04)]">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5">
          <div className="flex items-center gap-2">
            <span className="flex h-7 w-7 items-center justify-center rounded-xl bg-amber-100 text-amber-800 shrink-0">
              <Sparkles className="h-3.5 w-3.5" />
            </span>
            <h2 className="text-xs sm:text-sm font-bold text-stone-900">
              貼上{sourceLabel}指示（快速轉換為落貨格變更）
            </h2>
          </div>
          <span
            title={sheet?.gemini_model || '本地廣東話解析引擎'}
            className="rounded-full bg-white border border-amber-200 px-2.5 py-0.5 text-[10px] font-semibold text-amber-900"
          >
            {sheet?.gemini_ready ? 'AI 智慧解析已就緒' : '本地廣東話解析'}
          </span>
        </div>

        <div className="flex flex-col sm:flex-row gap-2.5">
          <textarea
            rows={2}
            value={instructionText}
            onChange={(e) => setInstructionText(e.target.value)}
            placeholder="例：灣仔經典牛角星期六日改做24個，朱古力酥星期一至五減2個，太古原味比高全部加3"
            className="flex-1 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs sm:text-sm text-stone-900 placeholder:text-stone-400 focus:border-amber-500 focus:outline-none"
          />
          <button
            type="button"
            disabled={!instructionText.trim() || parseMut.isPending || !sheet}
            onClick={() => parseMut.mutate()}
            className="sm:w-44 inline-flex items-center justify-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2.5 text-xs sm:text-sm font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-40 transition-colors shrink-0"
          >
            {parseMut.isPending ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Sparkles className="h-4 w-4" />
            )}
            解析並預覽變更
          </button>
        </div>
      </div>

      {/* Loading / Error State */}
      {isLoading && (
        <div className="rounded-2xl border border-[#E7E1D8] bg-white p-12 flex items-center justify-center gap-2 text-xs text-stone-500">
          <Loader2 className="h-4 w-4 animate-spin text-amber-700" />
          正在讀取分店熟包落貨表…
        </div>
      )}

      {isError && (
        <div className="rounded-2xl border border-rose-200 bg-rose-50 p-5 text-xs text-rose-900">
          <div className="font-bold text-sm mb-1">無法載入分店熟包落貨表</div>
          <div>{error instanceof Error ? error.message : String(error)}</div>
        </div>
      )}

      {/* Main Workbook Explorer */}
      {sheet && (
        <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          {/* View Mode Bar */}
          <div className="px-5 py-3.5 border-b border-[#E7E1D8] bg-[#FAF8F5]/80 flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex flex-wrap rounded-xl border border-[#E7E1D8] bg-white p-0.5">
              {[
                { id: 'shop' as const, label: '常規每週表（按分店）' },
                { id: 'special' as const, label: '節日／特別日臨時表' },
                { id: 'next_week' as const, label: '下星期預覽' },
                { id: 'product' as const, label: '跨 5 店單品對比' },
                { id: 'baked' as const, label: '熟包落貨表' },
                { id: 'mentaiko' as const, label: '明太子蒜球（唯讀）' },
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setViewMode(m.id)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                    viewMode === m.id
                      ? 'bg-[#F2EADF] text-stone-900'
                      : 'text-stone-500 hover:text-stone-800'
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>

            {(viewMode === 'shop' || viewMode === 'next_week') && (
              <div className="flex flex-wrap items-center gap-2.5">
                {viewMode === 'shop' && (
                  <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-stone-600 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={showRainCols}
                      onChange={(e) => setShowRainCols(e.target.checked)}
                      className="accent-amber-700"
                    />
                    顯示「大雨」欄位
                  </label>
                )}
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-stone-400" />
                  <input
                    type="text"
                    value={searchTerm}
                    onChange={(e) => setSearchTerm(e.target.value)}
                    placeholder="搜尋 SKU / 產品 / 麵團…"
                    className="rounded-xl border border-[#E7E1D8] bg-white pl-8 pr-3 py-1.5 text-xs text-stone-800 focus:outline-none focus:border-amber-500"
                  />
                </div>
              </div>
            )}
          </div>

          {/* VIEW 1: SHOP GRID */}
          {viewMode === 'shop' && activeShopData && (
            <div>
              {/* Shop Selector Strip */}
              <div className="px-5 py-3 border-b border-[#E7E1D8] flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-1.5">
                  {sheet.shop_order.map((sc) => {
                    const pendingInShop = Object.values(pendingMap).filter((p) => p.sheet_tab === sc).length
                    return (
                      <button
                        key={sc}
                        type="button"
                        onClick={() => setActiveShop(sc)}
                        className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                          activeShop === sc
                            ? 'bg-stone-900 text-white'
                            : 'bg-[#FAF8F5] text-stone-600 hover:bg-[#F2EADF] hover:text-stone-900'
                        }`}
                      >
                        <span>{sheet.shops[sc].shop_label}</span>
                        {pendingInShop > 0 && (
                          <span className="rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] font-bold text-stone-950 tabular-nums">
                            {pendingInShop}
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
                <div className="flex flex-wrap items-center gap-3 text-xs text-stone-400">
                  <span className="hidden lg:inline-flex items-center gap-1 text-[11px] text-stone-500">
                    <Keyboard className="h-3.5 w-3.5 text-amber-700" />
                    Enter 下一行 · 方向鍵移動 · 支援 Excel 貼上
                  </span>
                  <span className="tabular-nums">
                    共 {activeShopData.products.length} 項產品 · 生效日期：{activeShopData.effective_date || '今天'}
                  </span>
                </div>
              </div>

              {/* Sticky Header & Sticky Left Columns Table */}
              <div className="max-h-[60vh] overflow-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead className="sticky top-0 z-20">
                    <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5] text-stone-500 font-semibold">
                      <th className="sticky left-0 z-30 bg-[#FAF8F5] py-3 px-4 w-20">SKU</th>
                      <th className="sticky left-20 z-30 bg-[#FAF8F5] py-3 px-3 min-w-[155px] border-r border-[#E7E1D8]/70">
                        項目
                      </th>
                      <th className="py-3 px-3 w-28">麵團</th>
                      {visibleColumns.map((col) => (
                        <th
                          key={col.key}
                          className={`py-3 px-2 text-center min-w-[68px] ${
                            col.is_rain ? 'bg-sky-50/70 text-sky-700' : ''
                          }`}
                        >
                          {col.label}
                        </th>
                      ))}
                      <th className="py-3 px-4 text-right w-20">週總量</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E1D8]/60">
                    {filteredShopProducts.map((prod, rIdx) => (
                      <tr key={`${prod.row_num}-${prod.sku}`} className="group hover:bg-[#FAF8F5]">
                        <td className="sticky left-0 z-10 bg-white group-hover:bg-[#FAF8F5] py-2 px-4 font-mono font-semibold text-stone-600">
                          {prod.sku}
                        </td>
                        <td className="sticky left-20 z-10 bg-white group-hover:bg-[#FAF8F5] py-2 px-3 font-semibold text-stone-900 border-r border-[#E7E1D8]/70">
                          {prod.name}
                        </td>
                        <td className="py-2 px-3 text-[11px] text-stone-500">{prod.dough_name || '—'}</td>
                        {visibleColumns.map((col, cIdx) => {
                          const cell = prod.cells[col.key]
                          const pKey = `${activeShop}!${cell.a1}`
                          const pending = pendingMap[pKey]
                          const displayVal =
                            pending !== undefined
                              ? pending.new_value
                              : cell.value === null
                                ? ''
                                : String(cell.value)
                          const isDirty = pending !== undefined
                          return (
                            <td
                              key={col.key}
                              className={`py-1.5 px-1.5 text-center ${col.is_rain ? 'bg-sky-50/30' : ''}`}
                            >
                              <input
                                type="text"
                                inputMode="decimal"
                                data-grid="prod-shop"
                                data-r={rIdx}
                                data-c={cIdx}
                                disabled={cell.locked}
                                value={displayVal}
                                onFocus={(e) => e.currentTarget.select()}
                                onKeyDown={(e) =>
                                  handleExcelGridKeyDown(
                                    e,
                                    'prod-shop',
                                    rIdx,
                                    cIdx,
                                    filteredShopProducts.length,
                                    visibleColumns.length,
                                  )
                                }
                                onPaste={(e) => {
                                  const block = parseExcelClipboardBlock(e.clipboardData.getData('text'))
                                  if (!block) return
                                  e.preventDefault()
                                  block.forEach((pRow, dr) => {
                                    const targetProd = filteredShopProducts[rIdx + dr]
                                    if (!targetProd) return
                                    pRow.forEach((pVal, dc) => {
                                      const targetCol = visibleColumns[cIdx + dc]
                                      if (!targetCol) return
                                      const tCell = targetProd.cells[targetCol.key]
                                      if (!tCell || tCell.locked) return
                                      const clean = sanitizeGridNumericInput(pVal)
                                      if (clean !== null) {
                                        handleCellChange(activeShop, tCell.a1, tCell.value, clean)
                                      }
                                    })
                                  })
                                }}
                                onChange={(e) => {
                                  const clean = sanitizeGridNumericInput(e.target.value)
                                  if (clean !== null) {
                                    handleCellChange(activeShop, cell.a1, cell.value, clean)
                                  }
                                }}
                                className={`w-14 rounded-lg border px-1.5 py-1 text-center text-xs font-semibold tabular-nums focus:outline-none transition-colors ${
                                  cell.locked
                                    ? 'bg-stone-100 text-stone-400 border-stone-200 cursor-not-allowed'
                                    : isDirty
                                      ? 'border-amber-600 bg-amber-50 text-amber-950 ring-2 ring-amber-200/80'
                                      : 'border-[#E7E1D8] bg-white text-stone-900 focus:border-amber-500'
                                }`}
                              />
                            </td>
                          )
                        })}
                        <td className="py-2 px-4 text-right font-bold text-stone-700 tabular-nums">
                          {prod.weekly_total}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Live Dough Totals Footer Card */}
              <div className="border-t border-[#E7E1D8] bg-[#FAF8F5]/75 p-5">
                <div className="flex items-center gap-2 mb-3">
                  <Layers className="h-4 w-4 text-amber-700" />
                  <h3 className="text-xs font-bold text-stone-800">
                    {activeShopData.shop_label} 即時《麵團數量表》匯總
                  </h3>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5">
                  {activeShopData.dough_totals.map((d) => (
                    <div key={d.dough_name} className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs">
                      <div className="flex items-center justify-between font-bold text-stone-900 gap-2">
                        <span className="truncate">{d.dough_name}</span>
                        <span className="text-amber-800 tabular-nums shrink-0">{d.weekly_total}/週</span>
                      </div>
                      <div className="mt-1 text-[10px] text-stone-500 tabular-nums">
                        一至五 {d.totals.mon ?? 0}/{d.totals.tue ?? 0}/{d.totals.wed ?? 0}/{d.totals.thu ?? 0}/{d.totals.fri ?? 0} · 六日 {d.totals.sat ?? 0}/{d.totals.sun ?? 0}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* VIEW 2: CROSS-SHOP BY PRODUCT */}
          {viewMode === 'product' && (
            <div className="p-5 sm:p-6 space-y-4">
              <div className="flex flex-wrap items-center gap-3">
                <label className="text-xs font-bold text-stone-700">選擇單品橫向對比 5 店：</label>
                <select
                  value={selectedProductSku}
                  onChange={(e) => setSelectedProductSku(e.target.value)}
                  className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3.5 py-2 text-xs font-semibold text-stone-900 min-w-[260px] focus:bg-white focus:border-amber-500 focus:outline-none"
                >
                  {allProducts.map((p) => (
                    <option key={p.sku} value={p.sku}>
                      {p.sku} · {p.name} {p.dough ? `(${p.dough})` : ''}
                    </option>
                  ))}
                </select>
              </div>

              <div className="overflow-x-auto rounded-2xl border border-[#E7E1D8]">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5] text-stone-500 font-semibold">
                      <th className="py-3 px-4 w-32">分店</th>
                      {WEEKDAY_KEYS.map((w) => (
                        <th key={w.key} className="py-3 px-3 text-center">
                          星期{w.label}
                        </th>
                      ))}
                      <th className="py-3 px-4 text-right">週總量</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E1D8]/70">
                    {sheet.shop_order.map((sc, rIdx) => {
                      const prod = sheet.shops[sc].products.find((p) => p.sku === selectedProductSku)
                      if (!prod) {
                        return (
                          <tr key={sc}>
                            <td className="py-3 px-4 font-bold text-stone-700">{sheet.shops[sc].shop_label}</td>
                            <td colSpan={8} className="py-3 px-4 text-stone-400">
                              此分店未列出 {selectedProductSku}
                            </td>
                          </tr>
                        )
                      }
                      return (
                        <tr key={sc} className="hover:bg-[#FAF8F5]/60">
                          <td className="py-2.5 px-4 font-bold text-stone-900">{sheet.shops[sc].shop_label}</td>
                          {WEEKDAY_KEYS.map((w, cIdx) => {
                            const cell = prod.cells[w.key]
                            const pKey = `${sc}!${cell.a1}`
                            const pending = pendingMap[pKey]
                            const displayVal =
                              pending !== undefined
                                ? pending.new_value
                                : cell.value === null
                                  ? ''
                                  : String(cell.value)
                            return (
                              <td key={w.key} className="py-2 px-2 text-center">
                                <input
                                  type="text"
                                  inputMode="decimal"
                                  data-grid="prod-compare"
                                  data-r={rIdx}
                                  data-c={cIdx}
                                  disabled={cell.locked}
                                  value={displayVal}
                                  onFocus={(e) => e.currentTarget.select()}
                                  onKeyDown={(e) =>
                                    handleExcelGridKeyDown(
                                      e,
                                      'prod-compare',
                                      rIdx,
                                      cIdx,
                                      sheet.shop_order.length,
                                      WEEKDAY_KEYS.length,
                                    )
                                  }
                                  onChange={(e) => {
                                    const clean = sanitizeGridNumericInput(e.target.value)
                                    if (clean !== null) {
                                      handleCellChange(sc, cell.a1, cell.value, clean)
                                    }
                                  }}
                                  className={`w-14 rounded-lg border px-1.5 py-1 text-center text-xs font-semibold tabular-nums focus:outline-none ${
                                    pending !== undefined
                                      ? 'border-amber-600 bg-amber-50 text-amber-950 ring-2 ring-amber-200/80'
                                      : 'border-[#E7E1D8] bg-white text-stone-900 focus:border-amber-500'
                                  }`}
                                />
                              </td>
                            )
                          })}
                          <td className="py-2.5 px-4 text-right font-bold text-stone-800 tabular-nums">
                            {prod.weekly_total}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* VIEW: SPECIAL DAY / HOLIDAY TEMPORARY SHEET */}
          {viewMode === 'special' && <SpecialProductionTab sheet={sheet} />}

          {/* VIEW 3: 熟包落貨表 */}
          {viewMode === 'baked' && (
            <div className="p-5 sm:p-6 grid grid-cols-1 lg:grid-cols-2 gap-4">
              {sheet.baked_dispatch.map((block, bIdx) => (
                <div key={block.title} className="rounded-2xl border border-[#E7E1D8] overflow-hidden">
                  <div className="px-4 py-2.5 bg-[#FAF8F5] border-b border-[#E7E1D8] text-xs font-bold text-stone-800">
                    {block.title}
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse text-xs">
                      <thead>
                        <tr className="border-b border-[#E7E1D8]/70 text-stone-500">
                          <th className="py-2 px-3">項目</th>
                          {block.shops.map((sc) => (
                            <th key={sc} className="py-2 px-2 text-center">
                              {sc}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#E7E1D8]/50">
                        {block.items.map((item, rIdx) => (
                          <tr key={item.row_num}>
                            <td className="py-1.5 px-3 font-medium text-stone-800">{item.name}</td>
                            {block.shops.map((sc, cIdx) => {
                              const cell = item.cells[sc]
                              const pKey = `熟包落貨表!${cell.a1}`
                              const pending = pendingMap[pKey]
                              const val =
                                pending !== undefined
                                  ? pending.new_value
                                  : cell.value === null
                                    ? ''
                                    : String(cell.value)
                              const gridKey = `baked-${bIdx}`
                              return (
                                <td key={sc} className="py-1 px-1 text-center">
                                  {cell.raw.toLowerCase() === 'no input' && pending === undefined ? (
                                    <span className="text-[10px] text-stone-300">—</span>
                                  ) : (
                                    <input
                                      type="text"
                                      inputMode="decimal"
                                      data-grid={gridKey}
                                      data-r={rIdx}
                                      data-c={cIdx}
                                      disabled={cell.locked}
                                      value={val}
                                      onFocus={(e) => e.currentTarget.select()}
                                      onKeyDown={(e) =>
                                        handleExcelGridKeyDown(
                                          e,
                                          gridKey,
                                          rIdx,
                                          cIdx,
                                          block.items.length,
                                          block.shops.length,
                                        )
                                      }
                                      onChange={(e) => {
                                        const clean = sanitizeGridNumericInput(e.target.value)
                                        if (clean !== null) {
                                          handleCellChange('熟包落貨表', cell.a1, cell.value, clean)
                                        }
                                      }}
                                      className={`w-12 rounded-md border px-1 py-0.5 text-center text-xs tabular-nums focus:outline-none ${
                                        pending !== undefined
                                          ? 'border-amber-600 bg-amber-50 font-bold text-amber-950'
                                          : 'border-[#E7E1D8] bg-white text-stone-800 focus:border-amber-500'
                                      }`}
                                    />
                                  )}
                                </td>
                              )
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* VIEW 4: 明太子蒜球 (Read-only formula mirror) */}
          {viewMode === 'mentaiko' && (
            <div className="p-5 sm:p-6 space-y-4">
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-2.5 text-xs text-emerald-900">
                此分頁由各分店頁自動連動計算（修改各分店數字後會即時同步更新）。
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {sheet.mentaiko.map((block) => (
                  <div key={block.title} className="rounded-2xl border border-[#E7E1D8] overflow-hidden">
                    <div className="px-4 py-2.5 bg-[#FAF8F5] border-b border-[#E7E1D8] text-xs font-bold text-stone-800">
                      {block.title}
                    </div>
                    <table className="w-full text-left border-collapse text-xs">
                      <thead>
                        <tr className="border-b border-[#E7E1D8]/70 text-stone-500">
                          <th className="py-2 px-3">項目</th>
                          {block.shops.map((sc) => (
                            <th key={sc} className="py-2 px-2 text-center">
                              {sc}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#E7E1D8]/50">
                        {block.items.map((item) => (
                          <tr key={item.name}>
                            <td className="py-2 px-3 font-semibold text-stone-800">{item.name}</td>
                            {block.shops.map((sc) => (
                              <td key={sc} className="py-2 px-2 text-center font-semibold text-stone-700 tabular-nums">
                                {item.values[sc] || '—'}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* VIEW: NEXT WEEK / CALENDAR PREVIEW (with HK Public Holidays & Per-Day Rain Toggle) */}
          {viewMode === 'next_week' && (
            <div>
              {/* Week + Shop Controls */}
              <div className="px-5 py-3.5 border-b border-[#E7E1D8] flex flex-wrap items-center justify-between gap-3 bg-white">
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setPreviewWeekOffset((w) => w - 1)}
                    className="rounded-xl border border-[#E7E1D8] bg-white p-1.5 text-stone-600 hover:bg-[#FAF8F5]"
                    title="上一週"
                  >
                    <ChevronLeft className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setPreviewWeekOffset(0)}
                    className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors ${
                      previewWeekOffset === 0
                        ? 'bg-stone-900 text-white'
                        : 'border border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
                    }`}
                  >
                    今星期
                  </button>
                  <button
                    type="button"
                    onClick={() => setPreviewWeekOffset(1)}
                    className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors ${
                      previewWeekOffset === 1
                        ? 'bg-amber-700 text-white'
                        : 'border border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
                    }`}
                  >
                    下星期
                  </button>
                  <button
                    type="button"
                    onClick={() => setPreviewWeekOffset((w) => w + 1)}
                    className="rounded-xl border border-[#E7E1D8] bg-white p-1.5 text-stone-600 hover:bg-[#FAF8F5]"
                    title="下一週"
                  >
                    <ChevronRight className="h-4 w-4" />
                  </button>
                  <span className="ml-1 inline-flex items-center gap-1.5 text-xs font-bold text-stone-800 tabular-nums">
                    <Calendar className="h-3.5 w-3.5 text-amber-700" />
                    {nextWeekPreview.days[0]?.iso} ～ {nextWeekPreview.days[6]?.iso}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setPreviewShopScope('ALL')}
                    className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors ${
                      previewShopScope === 'ALL'
                        ? 'bg-stone-900 text-white'
                        : 'bg-[#FAF8F5] text-stone-600 hover:bg-[#F2EADF]'
                    }`}
                  >
                    全線 {sheet.shop_order.length} 店合計
                  </button>
                  {sheet.shop_order.map((sc) => (
                    <button
                      key={sc}
                      type="button"
                      onClick={() => setPreviewShopScope(sc)}
                      className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors ${
                        previewShopScope === sc
                          ? 'bg-stone-900 text-white'
                          : 'bg-[#FAF8F5] text-stone-600 hover:bg-[#F2EADF]'
                      }`}
                    >
                      {sc}
                    </button>
                  ))}
                </div>
              </div>

              <div className="px-5 py-2.5 bg-amber-50/45 border-b border-[#E7E1D8] flex flex-wrap items-center justify-between gap-2 text-[11px] text-stone-600">
                <span>
                  自動按香港公眾假期切換 <strong className="text-rose-700">紅日（日/假）</strong> 落貨量；點擊表頭 <strong className="text-sky-700">晴 / 大雨</strong> 可即時模擬落雨日減量。
                </span>
                <span className="font-bold text-stone-900 tabular-nums">
                  本週總計：{Math.round(nextWeekPreview.grandTotal).toLocaleString()} 件
                </span>
              </div>

              {/* Product Quantities by Exact Date */}
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-600">
                      <th className="py-2.5 px-4 font-semibold min-w-[200px] sticky left-0 bg-[#FAF8F5] z-10">
                        產品 / 麵團
                      </th>
                      {nextWeekPreview.days.map((d) => (
                        <th key={d.iso} className="py-2 px-2.5 text-center min-w-[96px]">
                          <div className="font-bold text-stone-900 tabular-nums">
                            {d.shortDate} ({d.dowLabel})
                          </div>
                          {d.holiday ? (
                            <div className="mt-0.5 inline-block rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-bold text-rose-700">
                              紅日 · {d.holiday}
                            </div>
                          ) : (
                            <div className="mt-0.5 text-[10px] text-stone-400">{d.badge}</div>
                          )}
                          <button
                            type="button"
                            onClick={() =>
                              setRainDates((prev) => ({ ...prev, [d.iso]: !prev[d.iso] }))
                            }
                            className={`mt-1 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold transition-colors ${
                              d.isRain
                                ? 'bg-sky-600 text-white'
                                : 'bg-white border border-[#E7E1D8] text-stone-500 hover:border-sky-300 hover:text-sky-700'
                            }`}
                          >
                            {d.isRain ? (
                              <>
                                <CloudRain className="h-3 w-3" /> 大雨
                              </>
                            ) : (
                              <>
                                <Sun className="h-3 w-3 text-amber-500" /> 晴天
                              </>
                            )}
                          </button>
                        </th>
                      ))}
                      <th className="py-2.5 px-3 text-right font-bold text-stone-900 min-w-[76px]">
                        週合計
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E1D8]/60">
                    {nextWeekPreview.rows.map((r) => (
                      <tr key={r.key} className="hover:bg-[#FAF8F5]/70">
                        <td className="py-2 px-4 sticky left-0 bg-white z-10">
                          <div className="font-semibold text-stone-900">
                            {r.sku ? (
                              <span className="font-mono text-[11px] text-stone-400 mr-1.5">{r.sku}</span>
                            ) : null}
                            {r.name}
                          </div>
                          <div className="text-[10px] text-stone-400">{r.dough}</div>
                        </td>
                        {r.qtys.map((q, idx) => (
                          <td
                            key={nextWeekPreview.days[idx].iso}
                            className={`py-2 px-2.5 text-center tabular-nums font-semibold ${
                              nextWeekPreview.days[idx].holiday
                                ? 'bg-rose-50/35 text-rose-900'
                                : nextWeekPreview.days[idx].isRain
                                  ? 'bg-sky-50/35 text-sky-900'
                                  : 'text-stone-800'
                            }`}
                          >
                            {q > 0 ? Math.round(q * 10) / 10 : <span className="text-stone-300">—</span>}
                          </td>
                        ))}
                        <td className="py-2 px-3 text-right font-bold text-amber-900 tabular-nums">
                          {Math.round(r.total * 10) / 10}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr className="bg-[#FAF8F5] border-t-2 border-[#E7E1D8] font-bold text-stone-900">
                      <td className="py-2.5 px-4 sticky left-0 bg-[#FAF8F5] z-10">每日合計（件）</td>
                      {nextWeekPreview.dayTotals.map((t, idx) => (
                        <td
                          key={nextWeekPreview.days[idx].iso}
                          className="py-2.5 px-2.5 text-center tabular-nums"
                        >
                          {Math.round(t).toLocaleString()}
                        </td>
                      ))}
                      <td className="py-2.5 px-3 text-right text-amber-800 tabular-nums">
                        {Math.round(nextWeekPreview.grandTotal).toLocaleString()}
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>

              {/* Daily Dough Totals Summary */}
              {nextWeekPreview.doughRows.length > 0 && (
                <div className="border-t border-[#E7E1D8] p-5 bg-[#FAF8F5]/40">
                  <div className="flex items-center gap-1.5 text-xs font-bold text-stone-900 mb-3">
                    <Layers className="h-4 w-4 text-amber-700" />
                    每日麵團總量預覽（{previewShopScope === 'ALL' ? `全線 ${sheet.shop_order.length} 店合計` : previewShopScope}）
                  </div>
                  <div className="overflow-x-auto rounded-xl border border-[#E7E1D8] bg-white">
                    <table className="w-full text-left border-collapse text-xs">
                      <thead>
                        <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-500">
                          <th className="py-2 px-3.5 font-semibold">麵團</th>
                          {nextWeekPreview.days.map((d) => (
                            <th key={d.iso} className="py-2 px-2.5 text-center tabular-nums">
                              {d.shortDate} ({d.dowLabel})
                            </th>
                          ))}
                          <th className="py-2 px-3 text-right font-bold text-stone-800">週合計</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#E7E1D8]/60">
                        {nextWeekPreview.doughRows.map((dr) => (
                          <tr key={dr.dough}>
                            <td className="py-2 px-3.5 font-semibold text-stone-900">{dr.dough}</td>
                            {dr.qtys.map((q, idx) => (
                              <td
                                key={nextWeekPreview.days[idx].iso}
                                className="py-2 px-2.5 text-center tabular-nums text-stone-700 font-medium"
                              >
                                {q > 0 ? Math.round(q * 10) / 10 : <span className="text-stone-300">—</span>}
                              </td>
                            ))}
                            <td className="py-2 px-3 text-right font-bold text-amber-900 tabular-nums">
                              {Math.round(dr.total * 10) / 10}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Workspace-Anchored Sticky Unsaved Changes Bar (never overlaps desktop sidebar) */}
      {pendingCount > 0 && (
        <div className="sticky bottom-4 z-30 flex justify-center pointer-events-none">
          <div className="pointer-events-auto flex flex-wrap items-center gap-3 rounded-2xl border border-amber-400/50 bg-stone-900 px-4 py-3 text-white shadow-xl animate-toast-in">
            <span className="text-xs font-semibold tabular-nums">
              已修改 <strong className="text-amber-400">{pendingCount}</strong> 個儲存格（尚未寫入）
            </span>
            <button
              type="button"
              onClick={() => setPendingMap({})}
              className="rounded-xl bg-stone-800 px-3 py-1.5 text-xs font-semibold text-stone-300 hover:bg-stone-700"
            >
              取消全部
            </button>
            <button
              type="button"
              disabled={previewMut.isPending}
              onClick={() => previewMut.mutate()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
            >
              {previewMut.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              預覽麵團影響並寫入
            </button>
          </div>
        </div>
      )}

      {/* Diff + Dough Impact Confirmation Modal (Esc closable) */}
      {confirmModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/40 backdrop-blur-[2px] p-4 animate-fade-in"
          onClick={() => setConfirmModal(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="確認寫入變更預覽"
            className="w-full max-w-3xl max-h-[88vh] overflow-y-auto rounded-2xl border border-[#E7E1D8] bg-white p-5 sm:p-6 shadow-2xl space-y-4 animate-scale-in"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-base sm:text-lg font-bold text-stone-900">確認寫入變更預覽</h3>
                <p className="text-xs text-stone-500 mt-0.5">
                  僅更新以下安全數值儲存格，完全不會改動任何試算表公式，且可隨時一鍵還原。
                </p>
              </div>
              <button
                type="button"
                onClick={() => setConfirmModal(null)}
                aria-label="關閉 (Esc)"
                className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {confirmModal.warnings.length > 0 && (
              <div className="rounded-2xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-950 space-y-1">
                <div className="font-bold flex items-center gap-1.5">
                  <AlertTriangle className="h-4 w-4 text-amber-700" />
                  解析提示
                </div>
                {confirmModal.warnings.map((w, i) => (
                  <div key={i}>• {w}</div>
                ))}
              </div>
            )}

            {confirmModal.edits.length > 0 ? (
              <div className="rounded-2xl border border-[#E7E1D8] overflow-hidden">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-500 font-semibold">
                      <th className="py-2.5 px-3">分店 / 格</th>
                      <th className="py-2.5 px-3">產品</th>
                      <th className="py-2.5 px-3">星期</th>
                      <th className="py-2.5 px-3 text-right">舊值 → 新值</th>
                      <th className="py-2.5 px-3 text-right">變動</th>
                      <th className="py-2.5 px-2"></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E1D8]/60">
                    {confirmModal.edits.map((ed, idx) => (
                      <tr key={`${ed.sheet_tab}-${ed.cell_a1}`}>
                        <td className="py-2 px-3 font-mono font-bold text-stone-700">
                          {ed.sheet_tab}!{ed.cell_a1}
                        </td>
                        <td className="py-2 px-3 font-semibold text-stone-900">
                          {ed.sku ? `${ed.sku} ` : ''}
                          {ed.product_name}
                        </td>
                        <td className="py-2 px-3 text-stone-600">{ed.day_label}</td>
                        <td className="py-2 px-3 text-right tabular-nums">
                          <span className="text-stone-400">{ed.old_value ?? '空'}</span>
                          <span className="mx-1.5 text-stone-300">→</span>
                          <span className="font-bold text-amber-800">{ed.new_value ?? '清空'}</span>
                        </td>
                        <td
                          className={`py-2 px-3 text-right font-bold tabular-nums ${
                            ed.delta > 0 ? 'text-emerald-700' : ed.delta < 0 ? 'text-rose-600' : 'text-stone-400'
                          }`}
                        >
                          {ed.delta > 0 ? `+${ed.delta}` : ed.delta}
                        </td>
                        <td className="py-2 px-2 text-right">
                          <button
                            type="button"
                            title="移除此項"
                            onClick={() =>
                              setConfirmModal((prev) =>
                                prev ? { ...prev, edits: prev.edits.filter((_, i) => i !== idx) } : null,
                              )
                            }
                            className="rounded p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-stone-500">
                未解析出需要更改的儲存格（可能數值與現時相同，或請補充更明確的分店及產品名稱）。
              </div>
            )}

            {confirmModal.doughImpacts.length > 0 && (
              <div className="rounded-2xl border border-sky-200 bg-sky-50/60 p-4 space-y-2">
                <div className="text-xs font-bold text-sky-900 flex items-center gap-1.5">
                  <Layers className="h-4 w-4 text-sky-700" />
                  《麵團數量表》即時連動變動預覽
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {confirmModal.doughImpacts.map((imp, idx) => (
                    <div
                      key={idx}
                      className="rounded-xl bg-white border border-sky-100 px-3 py-2 text-xs flex items-center justify-between gap-2"
                    >
                      <span className="font-semibold text-stone-800 truncate">
                        {imp.shop_code} · {imp.dough_name} ({imp.day_label})
                      </span>
                      <span className="tabular-nums font-bold shrink-0">
                        {imp.before} → <span className="text-sky-800">{imp.after}</span>{' '}
                        <span className={imp.delta > 0 ? 'text-emerald-700' : 'text-rose-600'}>
                          ({imp.delta > 0 ? `+${imp.delta}` : imp.delta})
                        </span>
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setConfirmModal(null)}
                className="rounded-xl border border-[#E7E1D8] bg-white px-4 py-2 text-xs font-semibold text-stone-600 hover:bg-[#FAF8F5]"
              >
                返回修改
              </button>
              <button
                type="button"
                disabled={confirmModal.edits.length === 0 || applyMut.isPending}
                onClick={() =>
                  applyMut.mutate({ edits: confirmModal.edits, note: confirmModal.note })
                }
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-5 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-40 shadow-xs"
              >
                {applyMut.isPending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <CheckCircle2 className="h-4 w-4" />
                )}
                {applyMut.isPending ? '寫入中…' : `確認寫入 ${confirmModal.edits.length} 個儲存格`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Audit History + 1-Click Undo Drawer (Esc closable) */}
      {historyOpen && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-stone-950/35 backdrop-blur-[2px] animate-fade-in"
          onClick={() => setHistoryOpen(false)}
        >
          <aside
            role="dialog"
            aria-modal="true"
            aria-label="落貨表修改紀錄與一鍵還原"
            className="w-full max-w-lg bg-white h-full overflow-y-auto p-6 shadow-2xl border-l border-[#E7E1D8] space-y-4 animate-slide-in-right"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[#E7E1D8] pb-4">
              <div>
                <h3 className="text-base font-bold text-stone-900">落貨表修改紀錄與一鍵還原</h3>
                <p className="text-xs text-stone-500 mt-0.5">每次寫入均會保存原值，隨時可恢復原狀</p>
              </div>
              <button
                type="button"
                onClick={() => setHistoryOpen(false)}
                aria-label="關閉 (Esc)"
                className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {auditData?.batches.length ? (
              <div className="space-y-3">
                {auditData.batches.map((b) => (
                  <div
                    key={b.batch_id}
                    className={`rounded-2xl border p-4 space-y-2.5 ${
                      b.rolled_back
                        ? 'border-stone-200 bg-stone-50/70 opacity-70'
                        : 'border-[#E7E1D8] bg-white'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-xs font-bold text-stone-900">
                          {b.instruction_note || '手動調整'}
                        </div>
                        <div className="text-[11px] text-stone-400 mt-0.5 tabular-nums">
                          {b.actor_email} · {b.created_at.replace('T', ' ').slice(0, 16)} · 共 {b.cell_count} 格
                        </div>
                      </div>
                      {b.rolled_back ? (
                        <span className="rounded-full bg-stone-200 px-2.5 py-0.5 text-[10px] font-bold text-stone-600">
                          已還原
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={undoMut.isPending}
                          onClick={() => undoMut.mutate(b.batch_id)}
                          className="inline-flex items-center gap-1 rounded-xl border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] font-semibold text-amber-900 hover:bg-amber-100 shrink-0"
                        >
                          <RotateCcw className="h-3 w-3" />
                          一鍵還原
                        </button>
                      )}
                    </div>

                    <div className="space-y-1 border-t border-[#E7E1D8]/60 pt-2 text-[11px]">
                      {b.changes.slice(0, 8).map((c, i) => (
                        <div key={i} className="flex items-center justify-between text-stone-600 gap-2">
                          <span className="truncate">
                            <strong className="font-mono">
                              {c.sheet_tab}!{c.cell_a1}
                            </strong>{' '}
                            {c.product_name} ({c.day_label})
                          </span>
                          <span className="tabular-nums font-semibold shrink-0">
                            {c.old_value || '空'} → <span className="text-amber-800">{c.new_value || '空'}</span>
                          </span>
                        </div>
                      ))}
                      {b.changes.length > 8 && (
                        <div className="text-stone-400">…及其他 {b.changes.length - 8} 項</div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="py-12 text-center text-xs text-stone-400">暫時未有修改紀錄</div>
            )}
          </aside>
        </div>
      )}
    </div>
  )
}
