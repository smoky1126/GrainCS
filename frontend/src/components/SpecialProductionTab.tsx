import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Calendar,
  FileSpreadsheet,
  Keyboard,
  Layers,
  Loader2,
  Plus,
  Printer,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { api } from '../api'
import { useToast } from './ui'
import type { ProductionSheetResponse, SpecialProductionPlan } from '../types'
import {
  handleExcelGridKeyDown,
  parseExcelClipboardBlock,
  sanitizeGridNumericInput,
} from '../utils/excelGridNav'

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

const TEMPLATE_OPTIONS = [
  { key: 'mon', label: '參考星期一' },
  { key: 'tue', label: '參考星期二' },
  { key: 'wed', label: '參考星期三' },
  { key: 'thu', label: '參考星期四' },
  { key: 'fri', label: '參考星期五' },
  { key: 'sat', label: '參考星期六' },
  { key: 'sun', label: '參考日/假' },
  { key: 'rain_wkday', label: '參考平日大雨' },
  { key: 'rain_sat', label: '參考週六大雨' },
  { key: 'rain_sun', label: '參考週日大雨' },
]

const DOW_LABELS = ['日', '一', '二', '三', '四', '五', '六']
const DOW_TO_KEY = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']

function getHkIsoOffset(offsetDays: number): string {
  const hkStr = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Hong_Kong',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())
  const [y, m, d] = hkStr.split('-').map(Number)
  const dt = new Date(Date.UTC(y, m - 1, d + offsetDays))
  return `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, '0')}-${String(dt.getUTCDate()).padStart(2, '0')}`
}

function fmtNum(v: number): string {
  return Math.abs(v - Math.round(v)) < 1e-6 ? String(Math.round(v)) : v.toFixed(1)
}

interface SpecialProductionTabProps {
  sheet: ProductionSheetResponse
}

export function SpecialProductionTab({ sheet }: SpecialProductionTabProps) {
  const qc = useQueryClient()
  const toast = useToast()

  const defaultStart = useMemo(() => getHkIsoOffset(1), [])
  const defaultEnd = useMemo(() => getHkIsoOffset(3), [])

  const [activePlanId, setActivePlanId] = useState<number | null>(null)
  const [title, setTitle] = useState<string>('')
  const [startDate, setStartDate] = useState<string>(defaultStart)
  const [endDate, setEndDate] = useState<string>(defaultEnd)
  const [note, setNote] = useState<string>('')
  const [overrides, setOverrides] = useState<Record<string, Record<string, Record<string, number>>>>({})
  const [dayTemplates, setDayTemplates] = useState<Record<string, string>>({})
  const [activeScope, setActiveScope] = useState<string>(sheet.shop_order[0] || 'WC')
  const [searchTerm, setSearchTerm] = useState<string>('')
  const [exporting, setExporting] = useState<string | null>(null)

  const { data: savedPlansData } = useQuery({
    queryKey: ['special-production-plans'],
    queryFn: api.listSpecialPlans,
  })
  const savedPlans = savedPlansData?.plans || []

  const saveMut = useMutation({
    mutationFn: () =>
      api.saveSpecialPlan({
        id: activePlanId,
        title: title.trim() || `特別日落貨表 (${startDate} ~ ${endDate})`,
        start_date: startDate,
        end_date: endDate,
        overrides,
        day_templates: dayTemplates,
        note,
      }),
    onSuccess: (res) => {
      setActivePlanId(res.plan.id)
      setTitle(res.plan.title)
      qc.invalidateQueries({ queryKey: ['special-production-plans'] })
      toast.success(`已儲存臨時方案「${res.plan.title}」（常規落貨表完全不受影響）`)
    },
    onError: (err) => {
      toast.error(`儲存失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const deleteMut = useMutation({
    mutationFn: (id: number) => api.deleteSpecialPlan(id),
    onSuccess: (res) => {
      if (activePlanId === res.deleted_id) {
        setActivePlanId(null)
      }
      qc.invalidateQueries({ queryKey: ['special-production-plans'] })
      toast.info('已刪除特別日臨時方案')
    },
    onError: (err) => {
      toast.error(`刪除失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const loadPlan = (plan: SpecialProductionPlan) => {
    setActivePlanId(plan.id)
    setTitle(plan.title)
    setStartDate(plan.start_date)
    setEndDate(plan.end_date)
    setNote(plan.note || '')
    setOverrides(plan.overrides || {})
    setDayTemplates(plan.day_templates || {})
    toast.info(`已載入臨時方案「${plan.title}」`)
  }

  const startNewPlan = () => {
    setActivePlanId(null)
    setTitle('')
    setStartDate(defaultStart)
    setEndDate(defaultEnd)
    setNote('')
    setOverrides({})
    setDayTemplates({})
  }

  // Build date columns (1..14 days)
  const dateRangeInfo = useMemo(() => {
    if (!startDate || !endDate) return { days: [], error: '請選擇開始及結束日期' }
    const [y1, m1, d1] = startDate.split('-').map(Number)
    const [y2, m2, d2] = endDate.split('-').map(Number)
    const dt1 = new Date(Date.UTC(y1, m1 - 1, d1))
    const dt2 = new Date(Date.UTC(y2, m2 - 1, d2))
    const diffDays = Math.round((dt2.getTime() - dt1.getTime()) / 86400000) + 1
    if (Number.isNaN(diffDays) || diffDays < 1) {
      return { days: [], error: '結束日期不能早於開始日期' }
    }
    if (diffDays > 14) {
      return { days: [], error: '單次特別落貨表最多支援連續 14 日，請縮短日期範圍' }
    }
    const days = Array.from({ length: diffDays }, (_, i) => {
      const dt = new Date(dt1.getTime())
      dt.setUTCDate(dt.getUTCDate() + i)
      const iso = `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, '0')}-${String(dt.getUTCDate()).padStart(2, '0')}`
      const dow = dt.getUTCDay()
      const holiday = HK_PUBLIC_HOLIDAYS[iso] || ''
      const defaultTpl = dow === 0 || holiday ? 'sun' : DOW_TO_KEY[dow]
      const tplKey = dayTemplates[iso] || defaultTpl
      return {
        iso,
        shortDate: `${dt.getUTCMonth() + 1}/${dt.getUTCDate()}`,
        dowLabel: DOW_LABELS[dow],
        holiday,
        tplKey,
      }
    })
    return { days, error: '' }
  }, [startDate, endDate, dayTemplates])

  const days = dateRangeInfo.days

  // Compute full per-shop + 3/F live matrix
  const computed = useMemo(() => {
    const shopChangedCounts: Record<string, number> = {}
    let totalChanges = 0

    const kfProducts = new Map<
      string,
      {
        key: string
        sku: string
        name: string
        dough: string
        qtys: number[]
        changedDays: boolean[]
        total: number
      }
    >()
    const kfDoughs = new Map<
      string,
      { dough: string; qtys: number[]; baseQtys: number[]; total: number }
    >()
    const kfDayTotals = days.map(() => 0)

    const shopMatrices: Record<
      string,
      {
        rows: {
          key: string
          sku: string
          name: string
          dough: string
          cells: { iso: string; baseQty: number; qty: number; changed: boolean; diff: number }[]
          total: number
        }[]
        dayTotals: number[]
        grandTotal: number
      }
    > = {}

    for (const sc of sheet.shop_order) {
      const sdata = sheet.shops[sc]
      if (!sdata) continue
      const shopDayTotals = days.map(() => 0)
      let shopChg = 0
      const rows = sdata.products.map((prod) => {
        const itemKey = prod.sku || prod.name
        const dough = prod.dough_name || '其他'
        let rowTot = 0

        let kfp = kfProducts.get(itemKey)
        if (!kfp) {
          kfp = {
            key: itemKey,
            sku: prod.sku,
            name: prod.name,
            dough,
            qtys: days.map(() => 0),
            changedDays: days.map(() => false),
            total: 0,
          }
          kfProducts.set(itemKey, kfp)
        }
        let kfd = kfDoughs.get(dough)
        if (!kfd) {
          kfd = {
            dough,
            qtys: days.map(() => 0),
            baseQtys: days.map(() => 0),
            total: 0,
          }
          kfDoughs.set(dough, kfd)
        }

        const cells = days.map((d, idx) => {
          let baseVal = prod.cells[d.tplKey]?.value ?? null
          if (baseVal === null && d.tplKey.startsWith('rain_')) {
            const [y, m, dayN] = d.iso.split('-').map(Number)
            const dow = new Date(Date.UTC(y, m - 1, dayN)).getUTCDay()
            const fbKey = d.tplKey === 'rain_sun' ? 'sun' : d.tplKey === 'rain_sat' ? 'sat' : DOW_TO_KEY[dow]
            baseVal = prod.cells[fbKey]?.value ?? null
          }
          const baseQty = baseVal !== null && !Number.isNaN(baseVal) ? baseVal : 0
          const ovVal = overrides[sc]?.[d.iso]?.[itemKey]
          const hasOv = ovVal !== undefined && !Number.isNaN(ovVal)
          const qty = hasOv ? ovVal : baseQty
          const changed = hasOv && Math.abs(qty - baseQty) > 1e-6
          if (changed) {
            shopChg += 1
            totalChanges += 1
            kfp!.changedDays[idx] = true
          }
          rowTot += qty
          shopDayTotals[idx] += qty
          kfDayTotals[idx] += qty
          kfp!.qtys[idx] += qty
          kfp!.total += qty
          kfd!.qtys[idx] += qty
          kfd!.baseQtys[idx] += baseQty
          kfd!.total += qty
          return { iso: d.iso, baseQty, qty, changed, diff: Math.round((qty - baseQty) * 10) / 10 }
        })

        return {
          key: itemKey,
          sku: prod.sku,
          name: prod.name,
          dough,
          cells,
          total: Math.round(rowTot * 10) / 10,
        }
      })

      shopChangedCounts[sc] = shopChg
      shopMatrices[sc] = {
        rows,
        dayTotals: shopDayTotals,
        grandTotal: shopDayTotals.reduce((a, b) => a + b, 0),
      }
    }

    const q = searchTerm.trim().toLowerCase()
    const filterFn = (r: { sku: string; name: string; dough: string }) =>
      !q ||
      r.sku.toLowerCase().includes(q) ||
      r.name.toLowerCase().includes(q) ||
      r.dough.toLowerCase().includes(q)

    const kfProductRows = Array.from(kfProducts.values()).filter(
      (r) => (r.total > 0 || r.changedDays.some(Boolean)) && filterFn(r),
    )
    const kfDoughRows = Array.from(kfDoughs.values()).filter((d) => d.total > 0)

    return {
      shopMatrices,
      shopChangedCounts,
      totalChanges,
      kfProductRows,
      kfDoughRows,
      kfDayTotals,
      kfGrandTotal: kfDayTotals.reduce((a, b) => a + b, 0),
      filterFn,
    }
  }, [sheet, days, overrides, searchTerm])

  const setSpecialCell = (shopCode: string, iso: string, itemKey: string, baseQty: number, raw: string) => {
    const clean = sanitizeGridNumericInput(raw)
    if (clean === null) return
    setOverrides((prev) => {
      const next = { ...prev }
      const shopMap = { ...(next[shopCode] || {}) }
      const dateMap = { ...(shopMap[iso] || {}) }
      if (clean === '' || clean === '.') {
        // Clearing sets to 0 if base > 0, or removes override if base is 0
        if (baseQty === 0) {
          delete dateMap[itemKey]
        } else {
          dateMap[itemKey] = 0
        }
      } else {
        const num = Number(clean)
        if (Math.abs(num - baseQty) < 1e-6) {
          delete dateMap[itemKey]
        } else {
          dateMap[itemKey] = num
        }
      }
      if (Object.keys(dateMap).length === 0) {
        delete shopMap[iso]
      } else {
        shopMap[iso] = dateMap
      }
      if (Object.keys(shopMap).length === 0) {
        delete next[shopCode]
      } else {
        next[shopCode] = shopMap
      }
      return next
    })
  }

  const handleExport = async (format: 'pdf' | 'xlsx', scope = 'all') => {
    if (dateRangeInfo.error || days.length === 0) {
      toast.error(dateRangeInfo.error || '請先選擇有效日期')
      return
    }
    const key = `${format}:${scope}`
    setExporting(key)
    try {
      const blob = await api.exportSpecialPlanBlob(format, {
        title: title.trim() || `特別日落貨表 (${startDate} ~ ${endDate})`,
        start_date: startDate,
        end_date: endDate,
        overrides,
        day_templates: dayTemplates,
        note,
        scope,
      })
      const blobUrl = URL.createObjectURL(blob)
      if (format === 'pdf') {
        window.open(blobUrl, '_blank', 'noopener,noreferrer')
        toast.success(
          scope === 'all'
            ? '已開啟全套可列印 PDF（第 1 頁為 3/F 總表，其後每分店獨立 1 頁）'
            : `已開啟 ${scope === '3f' ? '3/F 總表' : scope} 可列印 PDF`,
        )
      } else {
        const a = document.createElement('a')
        a.href = blobUrl
        a.download = `特別日落貨表_${startDate}_${endDate}.xlsx`
        document.body.appendChild(a)
        a.click()
        a.remove()
        toast.success('已下載多頁 Excel 檔案（含 3F_總表及 5 間分店工作表）')
      }
      window.setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000)
    } catch (err) {
      toast.error(`匯出失敗：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setExporting(null)
    }
  }

  const activeShopMatrix = activeScope !== '3F' ? computed.shopMatrices[activeScope] : null
  const visibleShopRows = activeShopMatrix
    ? activeShopMatrix.rows.filter(computed.filterFn)
    : []

  return (
    <div className="divide-y divide-[#E7E1D8]">
      {/* Saved Plans Strip */}
      <div className="px-5 py-3 bg-[#FAF8F5]/70 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 text-[11px] font-bold text-stone-600 mr-1">
            <Sparkles className="h-3.5 w-3.5 text-violet-600" />
            已儲存特別日方案：
          </span>
          <button
            type="button"
            onClick={startNewPlan}
            className={`inline-flex items-center gap-1 rounded-xl px-2.5 py-1 text-[11px] font-semibold transition-colors ${
              activePlanId === null
                ? 'bg-violet-700 text-white'
                : 'border border-[#E7E1D8] bg-white text-stone-700 hover:bg-violet-50'
            }`}
          >
            <Plus className="h-3 w-3" /> 新增方案
          </button>
          {savedPlans.map((p) => (
            <div key={p.id} className="inline-flex items-center">
              <button
                type="button"
                onClick={() => loadPlan(p)}
                className={`inline-flex items-center gap-1.5 rounded-l-xl px-2.5 py-1 text-[11px] font-semibold transition-colors border ${
                  activePlanId === p.id
                    ? 'border-violet-700 bg-violet-700 text-white'
                    : 'border-[#E7E1D8] bg-white text-stone-700 hover:border-violet-300 hover:bg-violet-50/50'
                }`}
              >
                <span>{p.title}</span>
                <span className="opacity-75 tabular-nums text-[10px]">
                  ({p.start_date.slice(5)}~{p.end_date.slice(5)})
                </span>
              </button>
              <button
                type="button"
                title="刪除此方案"
                onClick={() => {
                  if (window.confirm(`確定刪除特別日方案「${p.title}」？`)) {
                    deleteMut.mutate(p.id)
                  }
                }}
                className={`rounded-r-xl border border-l-0 px-1.5 py-1 text-[11px] transition-colors ${
                  activePlanId === p.id
                    ? 'border-violet-700 bg-violet-800 text-violet-200 hover:text-white'
                    : 'border-[#E7E1D8] bg-white text-stone-400 hover:text-rose-600 hover:bg-rose-50'
                }`}
              >
                <Trash2 className="h-3 w-3" />
              </button>
            </div>
          ))}
        </div>

        <span className="inline-flex items-center gap-1 rounded-full bg-violet-50 border border-violet-200 px-2.5 py-0.5 text-[11px] font-semibold text-violet-800">
          臨時專用 · 不改動常規 Google Sheet
        </span>
      </div>

      {/* Plan Configuration + Print/Export Actions */}
      <div className="p-5 bg-white space-y-3.5">
        <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
          <div className="md:col-span-4">
            <label className="block text-[11px] font-bold text-stone-500 mb-1">特別日方案名稱（會印在紙本標題）</label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="例：2026 聖誕特別落貨表 (24-26/12)"
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs font-semibold text-stone-900 focus:bg-white focus:border-violet-500 focus:outline-none"
            />
          </div>
          <div className="md:col-span-2">
            <label className="block text-[11px] font-bold text-stone-500 mb-1">開始日期</label>
            <input
              type="date"
              value={startDate}
              onChange={(e) => {
                setStartDate(e.target.value)
                if (e.target.value > endDate) setEndDate(e.target.value)
              }}
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-2.5 py-2 text-xs font-semibold text-stone-900 tabular-nums focus:bg-white focus:border-violet-500 focus:outline-none"
            />
          </div>
          <div className="md:col-span-2">
            <label className="block text-[11px] font-bold text-stone-500 mb-1">結束日期</label>
            <input
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-2.5 py-2 text-xs font-semibold text-stone-900 tabular-nums focus:bg-white focus:border-violet-500 focus:outline-none"
            />
          </div>
          <div className="md:col-span-4">
            <label className="block text-[11px] font-bold text-stone-500 mb-1">3/F 及分店特別指示（選填，列印於頁頂）</label>
            <input
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="例：平安夜牛角提早半小時出爐，所有分店加派紙袋"
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs text-stone-800 focus:bg-white focus:border-violet-500 focus:outline-none"
            />
          </div>
        </div>

        {/* Action Buttons Row */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={saveMut.isPending || Boolean(dateRangeInfo.error)}
              onClick={() => saveMut.mutate()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-stone-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-stone-800 disabled:opacity-50 transition-colors"
            >
              {saveMut.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
              {activePlanId ? '更新臨時方案' : '儲存臨時方案'}
            </button>

            <button
              type="button"
              disabled={Boolean(exporting) || Boolean(dateRangeInfo.error)}
              onClick={() => handleExport('pdf', 'all')}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-50 transition-colors"
            >
              {exporting === 'pdf:all' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Printer className="h-3.5 w-3.5" />}
              列印全套 PDF（3/F + 5 店）
            </button>

            <button
              type="button"
              disabled={Boolean(exporting) || Boolean(dateRangeInfo.error)}
              onClick={() => handleExport('pdf', activeScope === '3F' ? '3f' : activeScope)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50 transition-colors"
            >
              {exporting?.startsWith('pdf:') && exporting !== 'pdf:all' ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Printer className="h-3.5 w-3.5" />
              )}
              只印本頁 PDF（{activeScope === '3F' ? '3/F 總表' : activeScope}）
            </button>

            <button
              type="button"
              disabled={Boolean(exporting) || Boolean(dateRangeInfo.error)}
              onClick={() => handleExport('xlsx', 'all')}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs font-semibold text-emerald-900 hover:bg-emerald-100 disabled:opacity-50 transition-colors"
            >
              {exporting === 'xlsx:all' ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileSpreadsheet className="h-3.5 w-3.5" />
              )}
              匯出 Excel (.xlsx)
            </button>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <span className="tabular-nums text-stone-500">
              已臨時調整 <strong className="text-violet-700">{computed.totalChanges}</strong> 格
            </span>
            {computed.totalChanges > 0 && (
              <button
                type="button"
                onClick={() => setOverrides({})}
                className="inline-flex items-center gap-1 rounded-lg border border-[#E7E1D8] px-2 py-1 text-[11px] font-semibold text-stone-600 hover:bg-stone-100"
              >
                <RotateCcw className="h-3 w-3" /> 清空全部調整
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Date Range Validation Warning */}
      {dateRangeInfo.error ? (
        <div className="p-6 text-center text-xs font-semibold text-rose-700 bg-rose-50/50">
          {dateRangeInfo.error}
        </div>
      ) : (
        <div>
          {/* Scope Switcher (3/F + 5 Shops) + Search + Excel Keyboard Hint */}
          <div className="px-5 py-3 bg-[#FAF8F5]/60 border-b border-[#E7E1D8] flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setActiveScope('3F')}
                className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-bold transition-colors ${
                  activeScope === '3F'
                    ? 'bg-amber-700 text-white shadow-2xs'
                    : 'bg-white border border-amber-200 text-amber-900 hover:bg-amber-50'
                }`}
              >
                <Layers className="h-3.5 w-3.5" />
                3/F 廚房總表
              </button>
              {sheet.shop_order.map((sc) => {
                const chg = computed.shopChangedCounts[sc] || 0
                return (
                  <button
                    key={sc}
                    type="button"
                    onClick={() => setActiveScope(sc)}
                    className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                      activeScope === sc
                        ? 'bg-stone-900 text-white'
                        : 'bg-white border border-[#E7E1D8] text-stone-600 hover:bg-[#F2EADF] hover:text-stone-900'
                    }`}
                  >
                    <span>{sheet.shops[sc].shop_label}</span>
                    {chg > 0 && (
                      <span className="rounded-full bg-violet-500 px-1.5 py-0.2 text-[10px] font-bold text-white tabular-nums">
                        {chg}
                      </span>
                    )}
                  </button>
                )
              })}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <span className="hidden lg:inline-flex items-center gap-1 text-[11px] text-stone-500">
                <Keyboard className="h-3.5 w-3.5 text-amber-700" />
                Enter 下一行 · 方向鍵移動 · 支援 Excel 貼上
              </span>
              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-stone-400" />
                <input
                  type="text"
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  placeholder="搜尋 SKU / 產品 / 麵團…"
                  className="rounded-xl border border-[#E7E1D8] bg-white pl-8 pr-3 py-1.5 text-xs text-stone-800 focus:outline-none focus:border-violet-500"
                />
              </div>
            </div>
          </div>

          {/* SCOPE A: 3/F CENTRAL KITCHEN SUMMARY */}
          {activeScope === '3F' ? (
            <div className="p-5 space-y-5">
              {/* 3/F Dough Totals */}
              <div className="rounded-2xl border border-amber-200/80 bg-amber-50/25 overflow-hidden">
                <div className="px-4 py-2.5 bg-amber-50/80 border-b border-amber-200/80 flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-bold text-amber-950">
                    <Layers className="h-4 w-4 text-amber-700" />
                    一、3/F 麵團數量匯總表（已即時加總所有分店特別調整）
                  </span>
                  <span className="text-xs font-bold text-amber-900 tabular-nums">
                    全期合計：{fmtNum(computed.kfGrandTotal)} 件
                  </span>
                </div>
                <div className="overflow-x-auto bg-white">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-600">
                        <th className="py-2.5 px-4 font-semibold">麵團名稱</th>
                        {days.map((d) => (
                          <th key={d.iso} className="py-2 px-2.5 text-center tabular-nums">
                            <div className="font-bold text-stone-900">
                              {d.shortDate} ({d.dowLabel})
                            </div>
                            {d.holiday && (
                              <span className="inline-block rounded-full bg-rose-100 px-1.5 text-[10px] font-bold text-rose-700">
                                {d.holiday}
                              </span>
                            )}
                          </th>
                        ))}
                        <th className="py-2.5 px-4 text-right font-bold text-stone-900">合計</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E7E1D8]/60">
                      {computed.kfDoughRows.map((dr) => (
                        <tr key={dr.dough} className="hover:bg-[#FAF8F5]/60">
                          <td className="py-2 px-4 font-semibold text-stone-900">{dr.dough}</td>
                          {dr.qtys.map((q, idx) => {
                            const diff = Math.round((q - dr.baseQtys[idx]) * 10) / 10
                            const chg = Math.abs(diff) > 1e-6
                            return (
                              <td
                                key={days[idx].iso}
                                className={`py-2 px-2.5 text-center tabular-nums font-semibold ${
                                  chg ? 'bg-amber-50 text-amber-950' : 'text-stone-700'
                                }`}
                              >
                                {fmtNum(q)}
                                {chg && (
                                  <span
                                    className={`ml-1 text-[10px] font-bold ${
                                      diff > 0 ? 'text-emerald-700' : 'text-rose-600'
                                    }`}
                                  >
                                    ({diff > 0 ? `+${fmtNum(diff)}` : fmtNum(diff)})
                                  </span>
                                )}
                              </td>
                            )
                          })}
                          <td className="py-2 px-4 text-right font-bold text-amber-900 tabular-nums">
                            {fmtNum(dr.total)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* 3/F All-Shop Product Totals */}
              <div className="rounded-2xl border border-[#E7E1D8] overflow-hidden">
                <div className="px-4 py-2.5 bg-[#FAF8F5] border-b border-[#E7E1D8] flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-bold text-stone-900">
                    <Calendar className="h-4 w-4 text-amber-700" />
                    二、3/F 全線熟包總數表（5 店合計）
                  </span>
                  <span className="text-[11px] text-stone-500">黃底代表含特別日臨時調整</span>
                </div>
                <div className="max-h-[52vh] overflow-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead className="sticky top-0 z-10">
                      <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-600">
                        <th className="py-2.5 px-4 w-20">SKU</th>
                        <th className="py-2.5 px-3">產品名稱</th>
                        <th className="py-2.5 px-3">麵團</th>
                        {days.map((d) => (
                          <th key={d.iso} className="py-2 px-2.5 text-center tabular-nums">
                            {d.shortDate} ({d.dowLabel})
                          </th>
                        ))}
                        <th className="py-2.5 px-4 text-right font-bold">合計</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E7E1D8]/60">
                      {computed.kfProductRows.map((pr) => (
                        <tr key={pr.key} className="hover:bg-[#FAF8F5]/60">
                          <td className="py-2 px-4 font-mono text-stone-500">{pr.sku}</td>
                          <td className="py-2 px-3 font-semibold text-stone-900">{pr.name}</td>
                          <td className="py-2 px-3 text-[11px] text-stone-500">{pr.dough}</td>
                          {pr.qtys.map((q, idx) => (
                            <td
                              key={days[idx].iso}
                              className={`py-2 px-2.5 text-center tabular-nums font-semibold ${
                                pr.changedDays[idx] ? 'bg-amber-50 text-amber-950 font-bold' : 'text-stone-700'
                              }`}
                            >
                              {q > 0 ? fmtNum(q) : <span className="text-stone-300">—</span>}
                            </td>
                          ))}
                          <td className="py-2 px-4 text-right font-bold text-amber-900 tabular-nums">
                            {fmtNum(pr.total)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot>
                      <tr className="bg-[#FAF8F5] border-t-2 border-[#E7E1D8] font-bold text-stone-900">
                        <td colSpan={3} className="py-2.5 px-4">
                          全線每日總件數
                        </td>
                        {computed.kfDayTotals.map((t, idx) => (
                          <td key={days[idx].iso} className="py-2.5 px-2.5 text-center tabular-nums">
                            {fmtNum(t)}
                          </td>
                        ))}
                        <td className="py-2.5 px-4 text-right text-amber-800 tabular-nums">
                          {fmtNum(computed.kfGrandTotal)}
                        </td>
                      </tr>
                    </tfoot>
                  </table>
                </div>
              </div>
            </div>
          ) : (
            /* SCOPE B: EDITABLE PER-SHOP SPECIAL DAY GRID (with full Excel keyboard nav & paste) */
            <div>
              <div className="max-h-[60vh] overflow-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead className="sticky top-0 z-20">
                    <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5] text-stone-600">
                      <th className="sticky left-0 z-30 bg-[#FAF8F5] py-3 px-4 w-20 font-semibold">SKU</th>
                      <th className="sticky left-20 z-30 bg-[#FAF8F5] py-3 px-3 min-w-[160px] border-r border-[#E7E1D8]/70 font-semibold">
                        項目
                      </th>
                      <th className="py-3 px-3 w-28 font-semibold">麵團</th>
                      {days.map((d) => (
                        <th key={d.iso} className="py-2 px-2 text-center min-w-[106px]">
                          <div className="font-bold text-stone-900 tabular-nums">
                            {d.shortDate} ({d.dowLabel})
                          </div>
                          {d.holiday && (
                            <div className="mt-0.5 inline-block rounded-full bg-rose-100 px-1.5 text-[10px] font-bold text-rose-700">
                              紅日 · {d.holiday}
                            </div>
                          )}
                          <select
                            value={d.tplKey}
                            onChange={(e) =>
                              setDayTemplates((prev) => ({ ...prev, [d.iso]: e.target.value }))
                            }
                            title="切換此日期預設參考的星期落貨量"
                            className="mt-1 w-full rounded-md border border-[#E7E1D8] bg-white px-1 py-0.5 text-[10px] font-medium text-stone-600 focus:border-violet-500 focus:outline-none"
                          >
                            {TEMPLATE_OPTIONS.map((opt) => (
                              <option key={opt.key} value={opt.key}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </th>
                      ))}
                      <th className="py-3 px-4 text-right w-20 font-bold">合計</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E1D8]/60">
                    {visibleShopRows.map((row, rIdx) => (
                      <tr key={row.key} className="group hover:bg-[#FAF8F5]">
                        <td className="sticky left-0 z-10 bg-white group-hover:bg-[#FAF8F5] py-2 px-4 font-mono font-semibold text-stone-500">
                          {row.sku}
                        </td>
                        <td className="sticky left-20 z-10 bg-white group-hover:bg-[#FAF8F5] py-2 px-3 font-semibold text-stone-900 border-r border-[#E7E1D8]/70">
                          {row.name}
                        </td>
                        <td className="py-2 px-3 text-[11px] text-stone-500">{row.dough}</td>
                        {row.cells.map((cell, cIdx) => {
                          const ovRaw = overrides[activeScope]?.[cell.iso]?.[row.key]
                          const displayVal =
                            ovRaw !== undefined
                              ? fmtNum(ovRaw)
                              : cell.baseQty > 0
                                ? fmtNum(cell.baseQty)
                                : ''
                          return (
                            <td key={cell.iso} className="py-1.5 px-1.5 text-center">
                              <div className="flex flex-col items-center">
                                <input
                                  type="text"
                                  inputMode="decimal"
                                  data-grid="special-shop"
                                  data-r={rIdx}
                                  data-c={cIdx}
                                  value={displayVal}
                                  placeholder="0"
                                  onFocus={(e) => e.currentTarget.select()}
                                  onKeyDown={(e) =>
                                    handleExcelGridKeyDown(
                                      e,
                                      'special-shop',
                                      rIdx,
                                      cIdx,
                                      visibleShopRows.length,
                                      days.length,
                                    )
                                  }
                                  onPaste={(e) => {
                                    const block = parseExcelClipboardBlock(
                                      e.clipboardData.getData('text'),
                                    )
                                    if (!block) return
                                    e.preventDefault()
                                    block.forEach((pRow, dr) => {
                                      const targetRow = visibleShopRows[rIdx + dr]
                                      if (!targetRow) return
                                      pRow.forEach((pVal, dc) => {
                                        const targetCell = targetRow.cells[cIdx + dc]
                                        if (!targetCell) return
                                        setSpecialCell(
                                          activeScope,
                                          targetCell.iso,
                                          targetRow.key,
                                          targetCell.baseQty,
                                          pVal,
                                        )
                                      })
                                    })
                                  }}
                                  onChange={(e) =>
                                    setSpecialCell(
                                      activeScope,
                                      cell.iso,
                                      row.key,
                                      cell.baseQty,
                                      e.target.value,
                                    )
                                  }
                                  className={`w-16 rounded-lg border px-1.5 py-1 text-center text-xs font-semibold tabular-nums focus:outline-none transition-colors ${
                                    cell.changed
                                      ? 'border-violet-600 bg-violet-50 text-violet-950 ring-2 ring-violet-200/80'
                                      : 'border-[#E7E1D8] bg-white text-stone-900 focus:border-violet-500'
                                  }`}
                                />
                                {cell.changed && (
                                  <span
                                    className={`mt-0.5 text-[10px] font-bold tabular-nums ${
                                      cell.diff > 0 ? 'text-emerald-700' : 'text-rose-600'
                                    }`}
                                  >
                                    原{fmtNum(cell.baseQty)} ({cell.diff > 0 ? `+${fmtNum(cell.diff)}` : fmtNum(cell.diff)})
                                  </span>
                                )}
                              </div>
                            </td>
                          )
                        })}
                        <td className="py-2 px-4 text-right font-bold text-stone-800 tabular-nums">
                          {fmtNum(row.total)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  {activeShopMatrix && (
                    <tfoot>
                      <tr className="bg-[#FAF8F5] border-t-2 border-[#E7E1D8] font-bold text-stone-900">
                        <td colSpan={3} className="py-2.5 px-4">
                          {sheet.shops[activeScope]?.shop_label} 每日合計（件）
                        </td>
                        {activeShopMatrix.dayTotals.map((t, idx) => (
                          <td key={days[idx].iso} className="py-2.5 px-2 text-center tabular-nums">
                            {fmtNum(t)}
                          </td>
                        ))}
                        <td className="py-2.5 px-4 text-right text-amber-800 tabular-nums">
                          {fmtNum(activeShopMatrix.grandTotal)}
                        </td>
                      </tr>
                    </tfoot>
                  )}
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
