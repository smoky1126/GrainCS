import { Fragment, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Calendar,
  Clock,
  FileDown,
  FileSpreadsheet,
  Filter,
  Keyboard,
  Layers,
  Loader2,
  Plus,
  Printer,
  RotateCcw,
  Save,
  Search,
  ShieldCheck,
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
import {
  addDaysIso,
  getNotifyDeadlineIso,
  getProductionLeadTimeStatus,
  shortMd,
} from '../utils/productionLeadTime'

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
  { key: 'mon', label: '跟星期一' },
  { key: 'tue', label: '跟星期二' },
  { key: 'wed', label: '跟星期三' },
  { key: 'thu', label: '跟星期四' },
  { key: 'fri', label: '跟星期五' },
  { key: 'sat', label: '跟星期六' },
  { key: 'sun', label: '跟日/假' },
  { key: 'rain_wkday', label: '跟平日大雨' },
  { key: 'rain_sat', label: '跟週六大雨' },
  { key: 'rain_sun', label: '跟週日大雨' },
]

const DOW_LABELS = ['日', '一', '二', '三', '四', '五', '六']
const DOW_TO_KEY = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']

// Exact 6-group, 22-item 3/F 麵團數量表 matching live 分店熟包落貨表_v3
const DOUGH_GROUPS: [string, string[]][] = [
  ['酥類', ['牛角', '朱酥', '楓糖吐司', '鳳梨丹麥']],
  ['甜麵', ['甜1200g', '紫色70g', '甜50g', '琥珀100g']],
  ['咸麵', ['咸110g', '咸80g', '咸70g', '咸50g', '松露 50g', '紫菜50g', '蝦籽50g']],
  ['吐司麵', ['吐100g', '抹茶150g']],
  ['布里歐', ['布70g', '布60g', '朱古力布里歐']],
  ['其他', ['藜麥米枕', '芝士霸王']],
]
const CANONICAL_DOUGH_SET = new Set(DOUGH_GROUPS.flatMap(([, items]) => items))
const CHOC_BRIOCHE_WEIGHTS_G: Record<string, number> = {
  可可曲奇: 150,
  咖啡布里歐: 70,
  金莎榛子: 70,
}

function fmtNum(v: number): string {
  return Math.abs(v - Math.round(v)) < 1e-6 ? String(Math.round(v)) : v.toFixed(1)
}

function escHtml(s: string): string {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

interface SpecialProductionTabProps {
  sheet: ProductionSheetResponse
}

export function SpecialProductionTab({ sheet }: SpecialProductionTabProps) {
  const qc = useQueryClient()
  const toast = useToast()

  const leadTime = useMemo(() => getProductionLeadTimeStatus(), [])
  const defaultStart = leadTime.earliestShopIso
  const defaultEnd = useMemo(() => addDaysIso(defaultStart, 2), [defaultStart])

  const [activePlanId, setActivePlanId] = useState<number | null>(null)
  const [title, setTitle] = useState<string>('')
  const [startDate, setStartDate] = useState<string>(defaultStart)
  const [endDate, setEndDate] = useState<string>(defaultEnd)
  const [note, setNote] = useState<string>('')
  const [overrides, setOverrides] = useState<Record<string, Record<string, Record<string, number>>>>({})
  // Keeps active typing string (so Backspace to empty stays blank until user types or blurs)
  const [draftInputs, setDraftInputs] = useState<Record<string, string>>({})
  const [dayTemplates, setDayTemplates] = useState<Record<string, string>>({})
  const [activeScope, setActiveScope] = useState<string>(sheet.shop_order[0] || 'WC')
  const [kfDayTab, setKfDayTab] = useState<'ALL' | number>(0)
  const [bakedDayIdx, setBakedDayIdx] = useState<number>(0)
  const [searchTerm, setSearchTerm] = useState<string>('')
  const [changedOnly, setChangedOnly] = useState<boolean>(false)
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
      toast.success(`已儲存「${res.plan.title}」（常規落貨表完全唔受影響）`)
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
      toast.info('已刪除臨時方案')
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
    setDraftInputs({})
    setDayTemplates(plan.day_templates || {})
    setChangedOnly(false)
    toast.info(`已開啟「${plan.title}」`)
  }

  const startNewPlan = () => {
    setActivePlanId(null)
    setTitle('')
    setStartDate(defaultStart)
    setEndDate(defaultEnd)
    setNote('')
    setOverrides({})
    setDraftInputs({})
    setDayTemplates({})
    setChangedOnly(false)
  }

  // Build date columns (1..14 days)
  const dateRangeInfo = useMemo(() => {
    if (!startDate || !endDate) return { days: [], error: '請先揀開始同結束日期' }
    const [y1, m1, d1] = startDate.split('-').map(Number)
    const [y2, m2, d2] = endDate.split('-').map(Number)
    const dt1 = new Date(Date.UTC(y1, m1 - 1, d1))
    const dt2 = new Date(Date.UTC(y2, m2 - 1, d2))
    const diffDays = Math.round((dt2.getTime() - dt1.getTime()) / 86400000) + 1
    if (Number.isNaN(diffDays) || diffDays < 1) {
      return { days: [], error: '結束日期不能早過開始日期' }
    }
    if (diffDays > 14) {
      return { days: [], error: '一次最多支援連續 14 日，請縮短日期範圍' }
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

  // Compute full per-shop + exact 3/F 麵團數量表 live matrix
  const computed = useMemo(() => {
    const shopChangedCounts: Record<string, number> = {}
    let totalChanges = 0

    const rawDoughFinal: Record<string, Record<string, number[]>> = {}
    const rawDoughBase: Record<string, Record<string, number[]>> = {}
    const chocFinal: Record<string, number[]> = {}
    const chocBase: Record<string, number[]> = {}
    for (const sc of sheet.shop_order) {
      chocFinal[sc] = days.map(() => 0)
      chocBase[sc] = days.map(() => 0)
    }
    const extraDoughs: string[] = []
    const ensureDough = (dname: string) => {
      if (!rawDoughFinal[dname]) {
        rawDoughFinal[dname] = {}
        rawDoughBase[dname] = {}
        for (const sc of sheet.shop_order) {
          rawDoughFinal[dname][sc] = days.map(() => 0)
          rawDoughBase[dname][sc] = days.map(() => 0)
        }
        if (!CANONICAL_DOUGH_SET.has(dname) && !extraDoughs.includes(dname)) {
          extraDoughs.push(dname)
        }
      }
    }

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
          hasChange: boolean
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
        const dough = (prod.dough_name || '').trim()
        let rowTot = 0
        let rowChanged = false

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
            rowChanged = true
          }
          rowTot += qty
          shopDayTotals[idx] += qty

          if (dough) {
            ensureDough(dough)
            rawDoughFinal[dough][sc][idx] += qty
            rawDoughBase[dough][sc][idx] += baseQty
          }
          const cbW = CHOC_BRIOCHE_WEIGHTS_G[prod.name.trim()]
          if (cbW) {
            chocFinal[sc][idx] += (qty * cbW) / 1000
            chocBase[sc][idx] += (baseQty * cbW) / 1000
          }

          return { iso: d.iso, baseQty, qty, changed, diff: Math.round((qty - baseQty) * 10) / 10 }
        })

        return {
          key: itemKey,
          sku: prod.sku,
          name: prod.name,
          dough,
          cells,
          total: Math.round(rowTot * 10) / 10,
          hasChange: rowChanged,
        }
      })

      shopChangedCounts[sc] = shopChg
      shopMatrices[sc] = {
        rows,
        dayTotals: shopDayTotals,
        grandTotal: shopDayTotals.reduce((a, b) => a + b, 0),
      }
    }

    const hasChocBrioche = sheet.shop_order.some((sc) =>
      days.some((_, i) => chocFinal[sc][i] > 0 || chocBase[sc][i] > 0),
    )

    type KfDoughRow = {
      group: string
      dough: string
      unit: string
      qtys: number[]
      baseQtys: number[]
      changedDays: boolean[]
      byShop: Record<string, number[]>
      byShopBase: Record<string, number[]>
      byShopChanged: Record<string, boolean[]>
      total: number
    }

    const buildDoughRow = (group: string, dname: string): KfDoughRow | null => {
      const byShop: Record<string, number[]> = {}
      const byShopBase: Record<string, number[]> = {}
      const byShopChanged: Record<string, boolean[]> = {}
      const qtys = days.map(() => 0)
      const baseQtys = days.map(() => 0)
      const isChoc = dname === '朱古力布里歐' && hasChocBrioche
      const unit = isChoc ? 'kg' : ''

      for (const sc of sheet.shop_order) {
        const sVals: number[] = []
        const sBases: number[] = []
        const sChgs: boolean[] = []
        for (let idx = 0; idx < days.length; idx++) {
          let fv = 0
          let bv = 0
          if (isChoc) {
            fv = Math.round(chocFinal[sc][idx] * 10) / 10
            bv = Math.round(chocBase[sc][idx] * 10) / 10
          } else {
            const rf = rawDoughFinal[dname]?.[sc]?.[idx] ?? 0
            const rb = rawDoughBase[dname]?.[sc]?.[idx] ?? 0
            if (dname === '甜1200g') {
              fv = Math.round((rf / 12) * 100) / 100
              bv = Math.round((rb / 12) * 100) / 100
            } else {
              fv = Math.round(rf * 100) / 100
              bv = Math.round(rb * 100) / 100
            }
          }
          sVals.push(fv)
          sBases.push(bv)
          sChgs.push(Math.abs(fv - bv) > 1e-6)
          qtys[idx] += fv
          baseQtys[idx] += bv
        }
        byShop[sc] = sVals
        byShopBase[sc] = sBases
        byShopChanged[sc] = sChgs
      }

      const cleanQtys = qtys.map((x) => Math.round(x * 100) / 100)
      const cleanBases = baseQtys.map((x) => Math.round(x * 100) / 100)
      const changedDays = cleanQtys.map((x, i) => Math.abs(x - cleanBases[i]) > 1e-6)
      const total = Math.round(cleanQtys.reduce((a, b) => a + b, 0) * 100) / 100
      if (total <= 0 && !changedDays.some(Boolean)) return null
      return {
        group,
        dough: dname,
        unit,
        qtys: cleanQtys,
        baseQtys: cleanBases,
        changedDays,
        byShop,
        byShopBase,
        byShopChanged,
        total,
      }
    }

    const allKfDoughRows: KfDoughRow[] = []
    for (const [grp, dlist] of DOUGH_GROUPS) {
      for (const dname of dlist) {
        const r = buildDoughRow(grp, dname)
        if (r) allKfDoughRows.push(r)
      }
    }
    for (const dname of extraDoughs) {
      const r = buildDoughRow('其他', dname)
      if (r) allKfDoughRows.push(r)
    }

    const q = searchTerm.trim().toLowerCase()
    const filterFn = (r: { sku: string; name: string }) =>
      !q || r.sku.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)

    const kfDoughRows = allKfDoughRows.filter(
      (r) =>
        (!q || r.dough.toLowerCase().includes(q) || r.group.toLowerCase().includes(q)) &&
        (!changedOnly || r.changedDays.some(Boolean)),
    )

    // 3/F 熟包落貨表 (Baked breads baked at 3/F and dispatched to WC/JD/TW/HKU/TKS)
    const bakedBlocksByDow: Record<string, (typeof sheet.baked_dispatch)[number]> = {}
    let bakedShopOrder: string[] = []
    for (const blk of sheet.baked_dispatch || []) {
      const tLow = (blk.title || '').toLowerCase()
      for (const dk of ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']) {
        if (tLow.includes(dk)) {
          bakedBlocksByDow[dk] = blk
          if (bakedShopOrder.length === 0 && blk.shops.length > 0) {
            bakedShopOrder = [...blk.shops]
          }
          break
        }
      }
    }
    if (bakedShopOrder.length === 0) bakedShopOrder = [...sheet.shop_order]

    let bakedChangedTotal = 0
    const bakedDays = Object.keys(bakedBlocksByDow).length
      ? days.map((d) => {
          const [y, m, dayN] = d.iso.split('-').map(Number)
          const dowKey = DOW_TO_KEY[new Date(Date.UTC(y, m - 1, dayN)).getUTCDay()]
          const dk =
            d.tplKey === 'rain_sun'
              ? 'sun'
              : d.tplKey === 'rain_sat'
                ? 'sat'
                : d.tplKey === 'rain_wkday'
                  ? dowKey
                  : bakedBlocksByDow[d.tplKey]
                    ? d.tplKey
                    : dowKey
          const blk = bakedBlocksByDow[dk] || Object.values(bakedBlocksByDow)[0]
          const shopTotals: Record<string, number> = Object.fromEntries(bakedShopOrder.map((s) => [s, 0]))
          let grandTotal = 0
          let dayChanged = 0

          const rows: {
            name: string
            shops: Record<
              string,
              { baseQty: number; qty: number; changed: boolean; diff: number; noInput: boolean }
            >
            total: number
            hasChange: boolean
          }[] = []

          for (const it of blk.items) {
            const allNoInput = bakedShopOrder.every(
              (sc) => (it.cells[sc]?.raw || '').trim().toLowerCase() === 'no input',
            )
            if (allNoInput) continue
            const shopsMap: Record<
              string,
              { baseQty: number; qty: number; changed: boolean; diff: number; noInput: boolean }
            > = {}
            let rowTot = 0
            let rowChg = false
            for (const sc of bakedShopOrder) {
              const cinfo = it.cells[sc]
              const isNoInput = (cinfo?.raw || '').trim().toLowerCase() === 'no input'
              const baseQty = cinfo?.value !== null && cinfo?.value !== undefined ? cinfo.value : 0
              const ovVal = overrides[`BAKED_${sc}`]?.[d.iso]?.[it.name]
              const hasOv = ovVal !== undefined && !Number.isNaN(ovVal)
              const qty = hasOv ? ovVal : baseQty
              const changed = hasOv && Math.abs(qty - baseQty) > 1e-6
              if (changed) {
                rowChg = true
                dayChanged += 1
                bakedChangedTotal += 1
                totalChanges += 1
              }
              shopsMap[sc] = {
                baseQty,
                qty,
                changed,
                diff: Math.round((qty - baseQty) * 10) / 10,
                noInput: isNoInput && !hasOv,
              }
              rowTot += qty
              shopTotals[sc] += qty
            }
            grandTotal += rowTot
            rows.push({
              name: it.name,
              shops: shopsMap,
              total: Math.round(rowTot * 10) / 10,
              hasChange: rowChg,
            })
          }

          return {
            iso: d.iso,
            shortDate: d.shortDate,
            dowLabel: d.dowLabel,
            holiday: d.holiday,
            rows,
            shopTotals,
            grandTotal: Math.round(grandTotal * 10) / 10,
            changedCount: dayChanged,
          }
        })
      : []

    return {
      shopMatrices,
      shopChangedCounts,
      totalChanges,
      allKfDoughRows,
      kfDoughRows,
      bakedShopOrder,
      bakedDays,
      bakedChangedTotal,
      filterFn,
    }
  }, [sheet, days, overrides, searchTerm, changedOnly])

  const setSpecialCell = (
    shopCode: string,
    iso: string,
    itemKey: string,
    baseQty: number,
    raw: string,
    fromPaste = false,
  ) => {
    const clean = sanitizeGridNumericInput(raw)
    if (clean === null) return
    const draftKey = `${shopCode}|${iso}|${itemKey}`
    if (!fromPaste) {
      setDraftInputs((prev) => ({ ...prev, [draftKey]: clean }))
    }
    setOverrides((prev) => {
      const next = { ...prev }
      const shopMap = { ...(next[shopCode] || {}) }
      const dateMap = { ...(shopMap[iso] || {}) }
      if (clean === '' || clean === '.') {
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

  const clearDraftKey = (shopCode: string, iso: string, itemKey: string) => {
    const draftKey = `${shopCode}|${iso}|${itemKey}`
    setDraftInputs((prev) => {
      if (!(draftKey in prev)) return prev
      const copy = { ...prev }
      delete copy[draftKey]
      return copy
    })
  }

  const scaleActiveShop = (factor: number) => {
    if (activeScope === '3F') return
    const mat = computed.shopMatrices[activeScope]
    if (!mat) return
    setDraftInputs({})
    setOverrides((prev) => {
      const next = { ...prev }
      const shopMap: Record<string, Record<string, number>> = { ...(next[activeScope] || {}) }
      for (const row of mat.rows) {
        for (const cell of row.cells) {
          if (cell.baseQty <= 0) continue
          const scaled = Math.max(0, Math.round(cell.baseQty * factor))
          const dMap = { ...(shopMap[cell.iso] || {}) }
          if (scaled === cell.baseQty) {
            delete dMap[row.key]
          } else {
            dMap[row.key] = scaled
          }
          shopMap[cell.iso] = dMap
        }
      }
      next[activeScope] = shopMap
      return next
    })
    const pct = Math.round((factor - 1) * 100)
    toast.info(`已將 ${sheet.shops[activeScope]?.shop_label} 全店基準量調整 ${pct > 0 ? `+${pct}%` : `${pct}%`}`)
  }

  const resetActiveShop = () => {
    if (activeScope === '3F') return
    setDraftInputs({})
    setOverrides((prev) => {
      const next = { ...prev }
      delete next[activeScope]
      return next
    })
    toast.info(`已還原 ${sheet.shops[activeScope]?.shop_label} 為常規數字`)
  }

  /**
   * 100% browser-native, popup-blocker-proof hard-copy print sheet (3/F + 5 shops).
   * Opens synchronously inside the click handler with exact A4 page breaks & crisp HK Chinese fonts.
   */
  const handleInstantPrint = (scope: 'all' | '3f' | string) => {
    if (dateRangeInfo.error || days.length === 0) {
      toast.error(dateRangeInfo.error || '請先揀有效日期')
      return
    }
    const win = window.open('', '_blank')
    if (!win) {
      toast.error('瀏覽器封鎖了新分頁，請允許彈出視窗或改按「下載 PDF」')
      return
    }

    const planTitle = title.trim() || `特別日落貨表 (${startDate} ~ ${endDate})`
    const dateRangeStr = days.length === 1 ? days[0].iso : `${startDate} ～ ${endDate}`
    const printedAt = new Intl.DateTimeFormat('zh-HK', {
      timeZone: 'Asia/Hong_Kong',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    }).format(new Date())
    const scopeUp = scope.toUpperCase()
    const shopOrientClass = days.length > 5 ? 'l-page' : 'p-page'

    const pagesHtml: string[] = []
    const targetShops =
      scopeUp === 'ALL'
        ? sheet.shop_order
        : sheet.shop_order.filter((s) => s.toUpperCase() === scopeUp)
    const includeBaked = (scopeUp === 'ALL' || scopeUp === 'BAKED') && computed.bakedDays.length > 0
    const include3f = scopeUp === 'ALL' || scopeUp === '3F'

    // Chunk 1..6 days into groups of up to 3 days per A4 page; 7..14 days -> 1 Landscape summary page
    const bakedChunks: typeof computed.bakedDays[] = []
    if (includeBaked && computed.bakedDays.length <= 6) {
      for (let i = 0; i < computed.bakedDays.length; i += 3) {
        bakedChunks.push(computed.bakedDays.slice(i, i + 3))
      }
    }
    const kfChunks: number[][] = []
    if (include3f && days.length <= 6) {
      for (let i = 0; i < days.length; i += 3) {
        const grp: number[] = []
        for (let j = i; j < Math.min(i + 3, days.length); j++) grp.push(j)
        kfChunks.push(grp)
      }
    }

    const bakedPages = includeBaked ? (bakedChunks.length > 0 ? bakedChunks.length : 1) : 0
    const kfPages = include3f ? (kfChunks.length > 0 ? kfChunks.length : 1) : 0
    const totalPages = bakedPages + kfPages + targetShops.length
    let pageNo = 0

    const densityClass = (rowCount: number): string => {
      if (rowCount > 52) return 'dense-xl'
      if (rowCount > 40) return 'dense-lg'
      if (rowCount > 28) return 'dense-md'
      return ''
    }

    const dayHeadersHtml = days
      .map(
        (d) =>
          `<th>${escHtml(d.shortDate)} (${escHtml(d.dowLabel)})${
            d.holiday ? `<div class="hol">${escHtml(d.holiday)}</div>` : ''
          }</th>`,
      )
      .join('')

    // 0. 3/F 熟包落貨表 (1-3 days stacked cleanly on 1 single A4 Portrait page; 7-14d = 1 Landscape summary)
    if (includeBaked) {
      const bShops = computed.bakedShopOrder
      const bShopColsHtml = bShops.map((sc) => `<th>${escHtml(sc)}</th>`).join('')
      if (bakedChunks.length > 0) {
        for (const chunk of bakedChunks) {
          const chunkRange =
            chunk.length === 1
              ? `${chunk[0].shortDate} (${chunk[0].dowLabel})`
              : `${chunk[0].shortDate} ～ ${chunk[chunk.length - 1].shortDate}`
          const stackClass = chunk.length === 3 ? 'baked-stack-3' : chunk.length === 2 ? 'baked-stack-2' : ''
          const blocksHtml = chunk
            .map((bd) => {
              const rowsHtml = bd.rows
                .map((br) => {
                  const shopTds = bShops
                    .map((sc) => {
                      const scell = br.shops[sc]
                      if (!scell || scell.noInput) return `<td class="muted">-</td>`
                      return `<td class="${scell.changed ? 'chg' : ''}">${fmtNum(scell.qty)}${scell.changed ? '*' : ''}</td>`
                    })
                    .join('')
                  return `<tr><td class="left bold">${escHtml(br.name)}</td>${shopTds}<td class="right bold ${br.hasChange ? 'chg' : 'tot-col'}">${fmtNum(br.total)}${br.hasChange ? '*' : ''}</td></tr>`
                })
                .join('')
              const totTds = bShops.map((sc) => `<td>${fmtNum(bd.shopTotals[sc] || 0)}</td>`).join('')
              const holTag = bd.holiday ? ` ［紅日：${bd.holiday}］` : ''
              const chgTag = bd.changedCount > 0 ? ` · 臨時調整 ${bd.changedCount} 格` : ''
              return `
                <div class="day-block">
                  <div class="day-bar">
                    <span>${escHtml(bd.shortDate)} (${escHtml(bd.dowLabel)})${escHtml(holTag)}${escHtml(chgTag)}</span>
                    <span>當日合計：${fmtNum(bd.grandTotal)} 包</span>
                  </div>
                  <table class="zebra">
                    <thead><tr><th class="left" style="width:30%">熟包項目 (包)</th>${bShopColsHtml}<th class="right" style="width:13%">3/F 總計</th></tr></thead>
                    <tbody>${rowsHtml}</tbody>
                    <tfoot><tr><td class="left">各分店合計 (包)</td>${totTds}<td class="right">${fmtNum(bd.grandTotal)}</td></tr></tfoot>
                  </table>
                </div>
              `
            })
            .join('')

          pageNo += 1
          pagesHtml.push(`
            <section class="page p-page ${stackClass}">
              <div class="banner"><span>3/F 熟包落貨表 (${escHtml(chunkRange)}) ｜ ${escHtml(planTitle)}</span><span class="pg">第 ${pageNo}/${totalPages} 頁</span></div>
              <div class="meta">日期：${escHtml(dateRangeStr)}（共 ${days.length} 日）｜ 每頁顯示 ${chunk.length} 日分店明細（黃底 + * = 特別日臨時調整）｜ 列印：${escHtml(printedAt)}</div>
              ${note.trim() ? `<div class="note">特別指示：${escHtml(note.trim())}</div>` : ''}
              ${blocksHtml}
              <div class="foot">備註：黃底及 * 號代表此特別日臨時調整之 3/F 熟包數量（不影響常規每週落貨表）。</div>
            </section>
          `)
        }
      } else {
        const itemNames = computed.bakedDays[0]?.rows.map((r) => r.name) || []
        const rowsHtml = itemNames
          .map((iname) => {
            let sum = 0
            const tds = computed.bakedDays
              .map((bd) => {
                const br = bd.rows.find((x) => x.name === iname)
                const q = br?.total ?? 0
                sum += q
                return `<td class="${br?.hasChange ? 'chg' : ''}">${q > 0 || br?.hasChange ? `${fmtNum(q)}${br?.hasChange ? '*' : ''}` : '-'}</td>`
              })
              .join('')
            return `<tr><td class="left bold">${escHtml(iname)}</td>${tds}<td class="right bold tot-col">${fmtNum(sum)}</td></tr>`
          })
          .join('')
        const allSum = computed.bakedDays.reduce((a, b) => a + b.grandTotal, 0)
        const totTds = computed.bakedDays.map((bd) => `<td>${fmtNum(bd.grandTotal)}</td>`).join('')
        pageNo += 1
        pagesHtml.push(`
          <section class="page l-page">
            <div class="banner"><span>3/F 熟包落貨總表（全線 5 店合計） ｜ ${escHtml(planTitle)}</span><span class="pg">第 ${pageNo}/${totalPages} 頁</span></div>
            <div class="meta">日期：${escHtml(dateRangeStr)}（共 ${days.length} 日）｜ 合計：${fmtNum(allSum)} 包 ｜ 列印：${escHtml(printedAt)}</div>
            ${note.trim() ? `<div class="note">特別指示：${escHtml(note.trim())}</div>` : ''}
            <table class="zebra">
              <thead><tr><th class="left">熟包項目 (包)</th>${dayHeadersHtml}<th class="right">合計</th></tr></thead>
              <tbody>${rowsHtml}</tbody>
              <tfoot><tr><td class="left">每日合計 (包)</td>${totTds}<td class="right">${fmtNum(allSum)}</td></tr></tfoot>
            </table>
            <div class="foot">備註：黃底及 * 號代表此特別日臨時調整之 3/F 熟包數量。</div>
          </section>
        `)
      }
    }

    // 1. 3/F Central Kitchen — Dough Production Sheets (1d=Portrait; 2-3d side-by-side on 1 Landscape page!)
    if (include3f) {
      const shopColsHtml = sheet.shop_order.map((sc) => `<th>${escHtml(sc)}</th>`).join('')
      if (kfChunks.length > 0) {
        for (const idxChunk of kfChunks) {
          if (idxChunk.length === 1) {
            const dIdx = idxChunk[0]
            const d = days[dIdx]
            let curGrp = ''
            const rowsHtml = computed.allKfDoughRows
              .map((dr) => {
                let grpRow = ''
                if (dr.group !== curGrp) {
                  curGrp = dr.group
                  grpRow = `<tr class="grp"><td colspan="${sheet.shop_order.length + 2}" class="left">${escHtml(curGrp)}</td></tr>`
                }
                const lbl = dr.unit ? `${dr.dough} (${dr.unit})` : dr.dough
                const shopTds = sheet.shop_order
                  .map((sc) => {
                    const v = dr.byShop[sc]?.[dIdx] ?? 0
                    const chg = dr.byShopChanged[sc]?.[dIdx] ?? false
                    return `<td class="${chg ? 'chg' : ''}">${v > 0 || chg ? `${fmtNum(v)}${chg ? '*' : ''}` : '-'}</td>`
                  })
                  .join('')
                const tot = dr.qtys[dIdx] ?? 0
                const totChg = dr.changedDays[dIdx] ?? false
                return `${grpRow}<tr><td class="left bold">${escHtml(lbl)}</td>${shopTds}<td class="right bold ${totChg ? 'chg' : 'tot-col'}">${tot > 0 || totChg ? `${fmtNum(tot)}${totChg ? '*' : ''}` : '-'}</td></tr>`
              })
              .join('')

            pageNo += 1
            const holTag = d.holiday ? `（紅日：${d.holiday}）` : ''
            pagesHtml.push(`
              <section class="page p-page">
                <div class="banner"><span>3/F 麵團數量表 — ${escHtml(d.shortDate)} (${escHtml(d.dowLabel)})${escHtml(holTag)} ｜ ${escHtml(planTitle)}</span><span class="pg">第 ${pageNo}/${totalPages} 頁</span></div>
                <div class="meta">日期：${escHtml(d.iso)} ｜ 各分店明細及 3/F 總計（黃底 + * = 特別日臨時調整）｜ 列印：${escHtml(printedAt)}</div>
                ${note.trim() ? `<div class="note">特別指示：${escHtml(note.trim())}</div>` : ''}
                <table class="zebra">
                  <thead><tr><th class="left" style="width:28%">麵團項目</th>${shopColsHtml}<th class="right" style="width:13%">3/F 總計</th></tr></thead>
                  <tbody>${rowsHtml}</tbody>
                </table>
                <div class="foot">備註：甜1200g 已按原表 ÷12 換算；朱古力布里歐單位為 kg。黃底及 * 號代表此特別日臨時調整數量。</div>
              </section>
            `)
          } else {
            // 2 or 3 days side-by-side on 1 single A4 Landscape page
            const dFirst = days[idxChunk[0]]
            const dLast = days[idxChunk[idxChunk.length - 1]]
            const colsPerDay = sheet.shop_order.length + 1
            const totalCols = 1 + idxChunk.length * colsPerDay

            const topDayHdrs = idxChunk
              .map((dIdx) => {
                const d = days[dIdx]
                const hol = d.holiday ? ` [${d.holiday}]` : ''
                return `<th colspan="${colsPerDay}" class="day-hdr day-sep">${escHtml(d.shortDate)} (${escHtml(d.dowLabel)})${escHtml(hol)}</th>`
              })
              .join('')

            const subShopHdrs = idxChunk
              .map(() => {
                const sTh = sheet.shop_order
                  .map((sc, sIdx) => `<th class="${sIdx === 0 ? 'day-sep' : ''}">${escHtml(sc)}</th>`)
                  .join('')
                return `${sTh}<th class="right">3/F總</th>`
              })
              .join('')

            let curGrp = ''
            const rowsHtml = computed.allKfDoughRows
              .map((dr) => {
                let grpRow = ''
                if (dr.group !== curGrp) {
                  curGrp = dr.group
                  grpRow = `<tr class="grp"><td colspan="${totalCols}" class="left">${escHtml(curGrp)}</td></tr>`
                }
                const lbl = dr.unit ? `${dr.dough}(${dr.unit})` : dr.dough
                const dayBlocks = idxChunk
                  .map((dIdx) => {
                    const shopTds = sheet.shop_order
                      .map((sc, sIdx) => {
                        const v = dr.byShop[sc]?.[dIdx] ?? 0
                        const chg = dr.byShopChanged[sc]?.[dIdx] ?? false
                        const cls = `${chg ? 'chg' : ''} ${sIdx === 0 ? 'day-sep' : ''}`.trim()
                        return `<td class="${cls}">${v > 0 || chg ? `${fmtNum(v)}${chg ? '*' : ''}` : '-'}</td>`
                      })
                      .join('')
                    const tot = dr.qtys[dIdx] ?? 0
                    const totChg = dr.changedDays[dIdx] ?? false
                    return `${shopTds}<td class="right bold ${totChg ? 'chg' : 'tot-col'}">${tot > 0 || totChg ? `${fmtNum(tot)}${totChg ? '*' : ''}` : '-'}</td>`
                  })
                  .join('')
                return `${grpRow}<tr><td class="left bold">${escHtml(lbl)}</td>${dayBlocks}</tr>`
              })
              .join('')

            pageNo += 1
            pagesHtml.push(`
              <section class="page l-page ${idxChunk.length === 3 ? 'dough-side-3' : 'dough-side-2'}">
                <div class="banner"><span>3/F 麵團數量表 (${escHtml(dFirst.shortDate)} ～ ${escHtml(dLast.shortDate)}) ｜ ${escHtml(planTitle)}</span><span class="pg">第 ${pageNo}/${totalPages} 頁</span></div>
                <div class="meta">日期：${escHtml(dateRangeStr)}（並排顯示 ${idxChunk.length} 日各店明細及 3/F 總計，黃底 + * = 特別日臨時調整）｜ 列印：${escHtml(printedAt)}</div>
                ${note.trim() ? `<div class="note">特別指示：${escHtml(note.trim())}</div>` : ''}
                <table class="zebra">
                  <thead>
                    <tr><th class="left day-hdr" rowspan="2" style="width:${idxChunk.length === 3 ? '12%' : '15%'}">麵團項目</th>${topDayHdrs}</tr>
                    <tr>${subShopHdrs}</tr>
                  </thead>
                  <tbody>${rowsHtml}</tbody>
                </table>
                <div class="foot">備註：甜1200g 已按原表 ÷12 換算；朱古力布里歐單位為 kg。粗直線分隔不同日期；黃底及 * 號為特別日臨時調整。</div>
              </section>
            `)
          }
        }
      } else {
        let curGrp = ''
        const rowsHtml = computed.allKfDoughRows
          .map((dr) => {
            let grpRow = ''
            if (dr.group !== curGrp) {
              curGrp = dr.group
              grpRow = `<tr class="grp"><td colspan="${days.length + 2}" class="left">${escHtml(curGrp)}</td></tr>`
            }
            const lbl = dr.unit ? `${dr.dough} (${dr.unit})` : dr.dough
            const tds = dr.qtys
              .map((q, idx) => {
                const chg = dr.changedDays[idx]
                return `<td class="${chg ? 'chg' : ''}">${q > 0 || chg ? `${fmtNum(q)}${chg ? '*' : ''}` : '-'}</td>`
              })
              .join('')
            return `${grpRow}<tr><td class="left bold">${escHtml(lbl)}</td>${tds}<td class="right bold tot-col">${fmtNum(dr.total)}</td></tr>`
          })
          .join('')

        pageNo += 1
        pagesHtml.push(`
          <section class="page l-page">
            <div class="banner"><span>3/F 麵團數量總表（全線 5 店合計） ｜ ${escHtml(planTitle)}</span><span class="pg">第 ${pageNo}/${totalPages} 頁</span></div>
            <div class="meta">日期：${escHtml(dateRangeStr)}（共 ${days.length} 日）｜ 列印：${escHtml(printedAt)}</div>
            ${note.trim() ? `<div class="note">特別指示：${escHtml(note.trim())}</div>` : ''}
            <table class="zebra">
              <thead><tr><th class="left">麵團項目</th>${dayHeadersHtml}<th class="right">合計</th></tr></thead>
              <tbody>${rowsHtml}</tbody>
            </table>
            <div class="foot">備註：甜1200g 已按原表 ÷12 換算；朱古力布里歐單位為 kg。黃底及 * 號代表此特別日臨時調整數量。</div>
          </section>
        `)
      }
    }

    // 2. Dedicated Single-Page Handout per Retail Shop (exact 1 page per shop!)
    for (const sc of targetShops) {
      const mat = computed.shopMatrices[sc]
      const shopInfo = sheet.shops[sc]
      if (!mat || !shopInfo) continue

      const activeShopRows = mat.rows.filter((r) => r.total > 0 || r.hasChange)
      const rowsHtml = activeShopRows
        .map((row) => {
          const tds = row.cells
            .map(
              (c) =>
                `<td class="${c.changed ? 'chg' : ''}">${c.qty > 0 || c.changed ? `${fmtNum(c.qty)}${c.changed ? '*' : ''}` : '-'}</td>`,
            )
            .join('')
          return `<tr><td class="mono">${escHtml(row.sku)}</td><td class="left bold">${escHtml(row.name)}</td>${tds}<td class="right bold tot-col">${fmtNum(row.total)}</td></tr>`
        })
        .join('')

      const totalTds = mat.dayTotals.map((t) => `<td>${fmtNum(t)}</td>`).join('')
      const chgCount = computed.shopChangedCounts[sc] || 0

      pageNo += 1
      pagesHtml.push(`
        <section class="page ${shopOrientClass} ${densityClass(activeShopRows.length)}">
          <div class="banner"><span>分店落貨表 — ${escHtml(shopInfo.shop_label)} ｜ ${escHtml(planTitle)}</span><span class="pg">第 ${pageNo}/${totalPages} 頁</span></div>
          <div class="meta">日期：${escHtml(dateRangeStr)}（共 ${days.length} 日）｜ 本店總計：${fmtNum(mat.grandTotal)} 件 ｜ 臨時調整 ${chgCount} 格 ｜ 列印：${escHtml(printedAt)}</div>
          ${note.trim() ? `<div class="note">特別指示：${escHtml(note.trim())}</div>` : ''}
          <table class="zebra">
            <thead><tr><th>SKU</th><th class="left">項目</th>${dayHeadersHtml}<th class="right">合計</th></tr></thead>
            <tbody>${rowsHtml}</tbody>
            <tfoot><tr><td colspan="2" class="left">${escHtml(shopInfo.shop_label)} 每日合計</td>${totalTds}<td class="right">${fmtNum(mat.grandTotal)}</td></tr></tfoot>
          </table>
          <div class="foot">備註：黃底及 * 號代表此特別日臨時調整數量（不影響常規每週落貨表）。</div>
        </section>
      `)
    }

    const html = `<!doctype html>
<html lang="zh-HK">
<head>
  <meta charset="utf-8" />
  <title>${escHtml(planTitle)}</title>
  <style>
    @page { size: A4 portrait; margin: 7mm; }
    @page portrait-a4 { size: A4 portrait; margin: 7mm; }
    @page landscape-a4 { size: A4 landscape; margin: 7mm; }
    * { box-sizing: border-box; -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }
    body { margin: 0; font-family: "PingFang HK", "Microsoft JhengHei", "Noto Sans TC", sans-serif; color: #1c1917; font-size: 10.5px; background: #fff; }
    .toolbar { position: sticky; top: 0; background: #292524; color: #fff; padding: 10px 16px; display: flex; justify-content: space-between; align-items: center; gap: 12px; z-index: 10; }
    .toolbar button { background: #b45309; color: #fff; border: 0; border-radius: 8px; padding: 7px 14px; font-weight: 700; cursor: pointer; font-size: 12px; }
    .page { padding: 10px 14px; break-after: page; page-break-after: always; }
    .page.p-page { page: portrait-a4; }
    .page.l-page { page: landscape-a4; }
    .page:last-child { break-after: auto; page-break-after: auto; }
    .banner { background: #292524; color: #fff; font-weight: 700; font-size: 12.5px; padding: 6px 10px; border-radius: 4px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }
    .banner .pg { font-size: 10px; font-weight: 600; opacity: 0.9; white-space: nowrap; }
    .meta { margin: 4px 0 5px; color: #57534e; font-size: 9.2px; }
    .note { background: #fef3c7; border: 1px solid #f59e0b; color: #78350f; padding: 4px 8px; border-radius: 4px; margin-bottom: 5px; font-weight: 600; font-size: 9.2px; }
    .day-block { margin-bottom: 8px; break-inside: avoid; }
    .day-block:last-of-type { margin-bottom: 4px; }
    .day-bar { background: #92400e; color: #fff; font-weight: 700; font-size: 10.2px; padding: 3.5px 8px; display: flex; justify-content: space-between; align-items: center; border-radius: 3px 3px 0 0; }
    table { width: 100%; border-collapse: collapse; margin-bottom: 4px; }
    th, td { border: 1px solid #c7c1b8; padding: 3px 5px; text-align: center; line-height: 1.2; }
    th { background: #eee8de; font-weight: 700; font-size: 9.4px; }
    th.day-hdr { background: #92400e; color: #fff; font-size: 9.8px; }
    table.zebra tbody tr:nth-child(even) td { background: #f8f6f2; }
    td.tot-col { background: #f5f0e8 !important; font-weight: 700; }
    td.left, th.left { text-align: left; }
    td.right, th.right { text-align: right; }
    td.mono { font-family: ui-monospace, monospace; color: #57534e; font-size: 8.8px; width: 52px; }
    td.bold { font-weight: 700; }
    td.muted { color: #a8a29e; font-size: 9px; }
    td.chg { background: #fde68a !important; color: #78350f !important; font-weight: 800; }
    th.day-sep, td.day-sep { border-left: 2px solid #57534e !important; }
    tr.grp td { background: #ebe2d4 !important; color: #78350f; font-weight: 800; font-size: 9.3px; padding: 2.5px 6px; }
    tfoot td { background: #eee8de !important; font-weight: 800; border-top: 2px solid #8a837a; }
    .hol { font-size: 8.2px; color: #be123c; font-weight: 700; }
    .foot { font-size: 8.8px; color: #78716c; margin-top: 2px; }
    /* Stacked 2-3 day 3/F 熟包 layout so 3 days fit cleanly onto 1 A4 Portrait page */
    .baked-stack-2 th, .baked-stack-2 td { padding: 2.2px 4px; font-size: 9.4px; line-height: 1.16; }
    .baked-stack-3 .day-block { margin-bottom: 5px; }
    .baked-stack-3 .day-bar { font-size: 9.2px; padding: 2px 7px; }
    .baked-stack-3 th, .baked-stack-3 td { padding: 1.3px 4px; font-size: 8.5px; line-height: 1.1; }
    /* Side-by-side 2-3 day 3/F 麵團 Landscape layout */
    .dough-side-2 th, .dough-side-2 td { padding: 2px 3.5px; font-size: 8.8px; line-height: 1.14; }
    .dough-side-3 th, .dough-side-3 td { padding: 1.5px 2.5px; font-size: 8px; line-height: 1.1; }
    .dough-side-3 tr.grp td { font-size: 8.2px; padding: 1.5px 5px; }
    /* Auto-compact densities so 40-65 product shops always fit cleanly on 1 single A4 page */
    .dense-md th, .dense-md td { padding: 2px 4px; font-size: 9.5px; }
    .dense-lg th, .dense-lg td { padding: 1.5px 4px; font-size: 8.5px; line-height: 1.12; }
    .dense-lg td.mono, .dense-lg td.muted { font-size: 8px; }
    .dense-xl th, .dense-xl td { padding: 1px 3px; font-size: 7.8px; line-height: 1.08; }
    .dense-xl td.mono, .dense-xl td.muted { font-size: 7.3px; }
    @media print { .toolbar { display: none !important; } .page { padding: 0; } }
  </style>
</head>
<body>
  <div class="toolbar">
    <span>列印預覽：${escHtml(planTitle)}（共 ${pagesHtml.length} 頁獨立單張：3/F 熟包 + 3/F 麵團 + 每間分店各 1 頁，直接列印即可派發）</span>
    <button onclick="window.print()">立即列印 / 另存 PDF</button>
  </div>
  ${pagesHtml.join('\n')}
  <script>window.addEventListener('load', function(){ setTimeout(function(){ window.print(); }, 250); });</script>
</body>
</html>`

    win.document.open()
    win.document.write(html)
    win.document.close()
    toast.success(
      scopeUp === 'ALL'
        ? `已開啟全套列印頁（3/F + ${targetShops.length} 間分店，可直接列印或另存 PDF）`
        : `已開啟 ${scopeUp === '3F' ? '3/F 總表' : scopeUp} 列印頁`,
    )
  }

  /** Direct file download (never blocked by browser popup blockers). */
  const handleDownloadFile = async (format: 'pdf' | 'xlsx', scope = 'all') => {
    if (dateRangeInfo.error || days.length === 0) {
      toast.error(dateRangeInfo.error || '請先揀有效日期')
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
      const a = document.createElement('a')
      a.href = blobUrl
      a.download =
        format === 'pdf'
          ? `特別日落貨表_${startDate}_${endDate}_${scope}.pdf`
          : `特別日落貨表_${startDate}_${endDate}.xlsx`
      document.body.appendChild(a)
      a.click()
      a.remove()
      toast.success(
        format === 'pdf'
          ? '已下載全套 PDF 檔案（3/F 總表 + 5 間分店）'
          : '已下載 Excel 檔案（含 3F_總表及 5 間分店工作表）',
      )
      window.setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000)
    } catch (err) {
      toast.error(`下載失敗：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setExporting(null)
    }
  }

  const activeShopMatrix = activeScope !== '3F' ? computed.shopMatrices[activeScope] : null
  const visibleShopRows = activeShopMatrix
    ? activeShopMatrix.rows.filter(
        (r) => computed.filterFn(r) && (!changedOnly || r.hasChange),
      )
    : []

  return (
    <div className="divide-y divide-[#E7E1D8]">
      {/* Reassurance Banner — Clear, Friendly Cantonese */}
      <div className="px-5 py-2.5 bg-emerald-50/70 flex flex-wrap items-center justify-between gap-2 text-xs text-emerald-900">
        <span className="inline-flex items-center gap-1.5 font-semibold">
          <ShieldCheck className="h-4 w-4 text-emerald-700 shrink-0" />
          這裡只做「節日／特別日臨時表」，點改都<strong>唔會影響</strong>平時嘅常規 Google Sheet；改完直接按「一鍵列印」派比 3/F 同各分店！
        </span>
        {savedPlans.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-emerald-800/80 font-medium">已存方案：</span>
            <button
              type="button"
              onClick={startNewPlan}
              className={`inline-flex items-center gap-0.5 rounded-lg px-2 py-0.5 text-[11px] font-semibold transition-colors ${
                activePlanId === null
                  ? 'bg-emerald-700 text-white'
                  : 'bg-white border border-emerald-200 text-emerald-900 hover:bg-emerald-100'
              }`}
            >
              <Plus className="h-3 w-3" /> 新建
            </button>
            {savedPlans.map((p) => (
              <div key={p.id} className="inline-flex items-center">
                <button
                  type="button"
                  onClick={() => loadPlan(p)}
                  className={`inline-flex items-center gap-1 rounded-l-lg px-2 py-0.5 text-[11px] font-semibold border transition-colors ${
                    activePlanId === p.id
                      ? 'border-stone-900 bg-stone-900 text-white'
                      : 'border-emerald-200 bg-white text-stone-800 hover:bg-emerald-50'
                  }`}
                >
                  <span>{p.title}</span>
                  <span className="opacity-70 text-[10px] tabular-nums">
                    ({p.start_date.slice(5)})
                  </span>
                </button>
                <button
                  type="button"
                  title="刪除此方案"
                  onClick={() => {
                    if (window.confirm(`確定刪除「${p.title}」？`)) {
                      deleteMut.mutate(p.id)
                    }
                  }}
                  className={`rounded-r-lg border border-l-0 px-1.5 py-0.5 text-[11px] transition-colors ${
                    activePlanId === p.id
                      ? 'border-stone-900 bg-stone-800 text-stone-300 hover:text-white'
                      : 'border-emerald-200 bg-white text-stone-400 hover:text-rose-600'
                  }`}
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* STEP 1 & STEP 3: Simple Setup + Print/Export Bar */}
      <div className="p-5 bg-white space-y-4">
        {/* Lead-Time Cutoff Strip (13:00 HK cutoff · 3 days 3/F 熟包 · 5 days 分店/麵團) */}
        <div className="rounded-xl border border-amber-200/90 bg-amber-50/55 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-amber-950">
          <span className="inline-flex items-center gap-1.5 font-semibold">
            <Clock className="h-3.5 w-3.5 text-amber-700 shrink-0" />
            3/F 備料截單提示（每日 <strong>13:00 前</strong>通知秤粉 · 現時 {leadTime.hkTimeLabel}
            {leadTime.afterCutoff ? '，已過今日截單' : '，今日仍可截單'}）：
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setStartDate(leadTime.earliestBakedIso)
                setEndDate(leadTime.earliestBakedIso)
                setActiveScope('BAKED')
              }}
              title="3/F 熟包 3 日流程：Day1 13:00前秤粉 → Day2 打麵焗 → Day3 運店"
              className="rounded-lg border border-amber-300 bg-white px-2 py-0.5 font-bold text-amber-900 hover:bg-amber-100 transition-colors"
            >
              3/F 熟包（3日）最早：{shortMd(leadTime.earliestBakedIso)}
            </button>
            <button
              type="button"
              onClick={() => {
                setStartDate(leadTime.earliestShopIso)
                setEndDate(addDaysIso(leadTime.earliestShopIso, 2))
                if (activeScope === 'BAKED') setActiveScope(sheet.shop_order[0] || 'WC')
              }}
              title="分店自焗／麵團 5 日流程：Day1 13:00前秤粉 → Day2 打麵急凍 → Day3 運店 → Day4 整形 → Day5 焗賣"
              className="rounded-lg border border-amber-300 bg-white px-2 py-0.5 font-bold text-amber-900 hover:bg-amber-100 transition-colors"
            >
              分店／麵團（5日）最早：{shortMd(leadTime.earliestShopIso)}
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-bold text-stone-900">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-amber-700 text-[11px] font-bold text-white">
              1
            </span>
            <span>揀特別日期及標題（自動預填常規數字及香港紅日）</span>
          </div>
          <div className="flex items-center gap-1.5 text-[11px]">
            <span className="text-stone-400">快速日期：</span>
            <button
              type="button"
              onClick={() => setEndDate(startDate)}
              className="rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2 py-0.5 font-semibold text-stone-700 hover:bg-amber-50"
            >
              只做單日
            </button>
            <button
              type="button"
              onClick={() => setEndDate(addDaysIso(startDate, 2))}
              className="rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2 py-0.5 font-semibold text-stone-700 hover:bg-amber-50"
            >
              連續 3 日
            </button>
            <button
              type="button"
              onClick={() => setEndDate(addDaysIso(startDate, 6))}
              className="rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2 py-0.5 font-semibold text-stone-700 hover:bg-amber-50"
            >
              連續 7 日
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-12 gap-3">
          <div className="lg:col-span-2">
            <label className="block text-[11px] font-semibold text-stone-500 mb-1">開始日期</label>
            <input
              type="date"
              value={startDate}
              onChange={(e) => {
                setStartDate(e.target.value)
                if (e.target.value > endDate) setEndDate(e.target.value)
              }}
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-2.5 py-2 text-xs font-semibold text-stone-900 tabular-nums focus:bg-white focus:border-amber-500 focus:outline-none"
            />
          </div>
          <div className="lg:col-span-2">
            <label className="block text-[11px] font-semibold text-stone-500 mb-1">結束日期（可同日）</label>
            <input
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-2.5 py-2 text-xs font-semibold text-stone-900 tabular-nums focus:bg-white focus:border-amber-500 focus:outline-none"
            />
          </div>
          <div className="lg:col-span-4">
            <label className="block text-[11px] font-semibold text-stone-500 mb-1">表格標題（印在紙本頂部）</label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="例：聖誕特別落貨表 (24-26/12)"
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs font-semibold text-stone-900 focus:bg-white focus:border-amber-500 focus:outline-none"
            />
          </div>
          <div className="lg:col-span-4">
            <label className="block text-[11px] font-semibold text-stone-500 mb-1">給 3/F 及分店備註（選填）</label>
            <input
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="例：平安夜提早半小時出爐"
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs text-stone-800 focus:bg-white focus:border-amber-500 focus:outline-none"
            />
          </div>
        </div>

        {/* Clean Action Bar */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 pt-2 border-t border-[#E7E1D8]/70">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-bold text-stone-500">列印／匯出：</span>
            <button
              type="button"
              disabled={Boolean(dateRangeInfo.error)}
              onClick={() => handleInstantPrint('all')}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-bold text-white shadow-xs hover:bg-amber-800 disabled:opacity-50 transition-colors"
            >
              <Printer className="h-3.5 w-3.5" />
              一鍵列印全套紙本（3/F + 5 間分店）
            </button>

            <button
              type="button"
              disabled={Boolean(dateRangeInfo.error)}
              onClick={() =>
                handleInstantPrint(
                  activeScope === '3F' ? '3f' : activeScope === 'BAKED' ? 'baked' : activeScope,
                )
              }
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50 transition-colors"
            >
              <Printer className="h-3.5 w-3.5" />
              只印 {activeScope === '3F' ? '3/F 麵團' : activeScope === 'BAKED' ? '3/F 熟包' : activeScope}
            </button>

            <button
              type="button"
              disabled={Boolean(exporting) || Boolean(dateRangeInfo.error)}
              onClick={() => handleDownloadFile('pdf', 'all')}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-50 transition-colors"
            >
              {exporting === 'pdf:all' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileDown className="h-3.5 w-3.5 text-amber-700" />}
              下載 PDF
            </button>

            <button
              type="button"
              disabled={Boolean(exporting) || Boolean(dateRangeInfo.error)}
              onClick={() => handleDownloadFile('xlsx', 'all')}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-xs font-semibold text-emerald-900 hover:bg-emerald-100 disabled:opacity-50 transition-colors"
            >
              {exporting === 'xlsx:all' ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FileSpreadsheet className="h-3.5 w-3.5" />
              )}
              下載 Excel
            </button>

            <button
              type="button"
              disabled={saveMut.isPending || Boolean(dateRangeInfo.error)}
              onClick={() => saveMut.mutate()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-stone-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-stone-800 disabled:opacity-50 transition-colors"
            >
              {saveMut.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
              {activePlanId ? '更新草稿' : '儲存草稿'}
            </button>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <span className="tabular-nums text-stone-500">
              已臨時改動 <strong className="text-violet-700">{computed.totalChanges}</strong> 格
            </span>
            {computed.totalChanges > 0 && (
              <button
                type="button"
                onClick={() => {
                  setOverrides({})
                  setDraftInputs({})
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-[#E7E1D8] px-2 py-1 text-[11px] font-semibold text-stone-600 hover:bg-stone-100"
              >
                <RotateCcw className="h-3 w-3" /> 全部重設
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
          {/* STEP 2: Shop & 3/F Switcher + Quick Scale + Search */}
          <div className="px-5 py-3 bg-[#FAF8F5]/75 border-b border-[#E7E1D8] space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-amber-700 text-[11px] font-bold text-white mr-0.5">
                  2
                </span>
                {sheet.shop_order.map((sc) => {
                  const chg = computed.shopChangedCounts[sc] || 0
                  return (
                    <button
                      key={sc}
                      type="button"
                      onClick={() => setActiveScope(sc)}
                      className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                        activeScope === sc
                          ? 'bg-stone-900 text-white shadow-2xs'
                          : 'bg-white border border-[#E7E1D8] text-stone-700 hover:bg-[#F2EADF]'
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
                {computed.bakedDays.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setActiveScope('BAKED')}
                    className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-bold transition-colors ${
                      activeScope === 'BAKED'
                        ? 'bg-amber-700 text-white shadow-2xs'
                        : 'bg-amber-50 border border-amber-300 text-amber-900 hover:bg-amber-100'
                    }`}
                  >
                    <Calendar className="h-3.5 w-3.5" />
                    <span>3/F 熟包落貨表</span>
                    {computed.bakedChangedTotal > 0 && (
                      <span className="rounded-full bg-violet-500 px-1.5 py-0.2 text-[10px] font-bold text-white tabular-nums">
                        {computed.bakedChangedTotal}
                      </span>
                    )}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setActiveScope('3F')}
                  className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-bold transition-colors ${
                    activeScope === '3F'
                      ? 'bg-amber-700 text-white shadow-2xs'
                      : 'bg-amber-50 border border-amber-300 text-amber-900 hover:bg-amber-100'
                  }`}
                >
                  <Layers className="h-3.5 w-3.5" />
                  3/F 麵團數量表
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setChangedOnly((v) => !v)}
                  className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1.5 text-[11px] font-semibold transition-colors ${
                    changedOnly
                      ? 'border-violet-400 bg-violet-100 text-violet-900'
                      : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-stone-50'
                  }`}
                >
                  <Filter className="h-3 w-3" />
                  只看已改 ({computed.totalChanges})
                </button>
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-stone-400" />
                  <input
                    type="text"
                    value={searchTerm}
                    onChange={(e) => setSearchTerm(e.target.value)}
                    placeholder="搵包名 / SKU…"
                    className="w-40 rounded-xl border border-[#E7E1D8] bg-white pl-8 pr-2.5 py-1.5 text-xs text-stone-800 focus:outline-none focus:border-amber-500"
                  />
                </div>
              </div>
            </div>

            {/* Quick Helpers Row */}
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-stone-500">
              <span className="inline-flex items-center gap-1.5">
                <Keyboard className="h-3.5 w-3.5 text-amber-700" />
                像 Excel 一樣操作：按 <strong>Enter</strong> 跳下一行 · <strong>方向鍵</strong>移動 · 支援直接貼上多行數字
              </span>
              {activeScope !== '3F' && activeScope !== 'BAKED' && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-stone-400">快速全店加減：</span>
                  <button
                    type="button"
                    onClick={() => scaleActiveShop(1.1)}
                    className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-emerald-700 hover:bg-emerald-50"
                  >
                    +10%
                  </button>
                  <button
                    type="button"
                    onClick={() => scaleActiveShop(1.2)}
                    className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-emerald-700 hover:bg-emerald-50"
                  >
                    +20%
                  </button>
                  <button
                    type="button"
                    onClick={() => scaleActiveShop(0.8)}
                    className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-rose-700 hover:bg-rose-50"
                  >
                    -20%
                  </button>
                  {(computed.shopChangedCounts[activeScope] || 0) > 0 && (
                    <button
                      type="button"
                      onClick={resetActiveShop}
                      className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-stone-600 hover:bg-stone-100"
                    >
                      還原此店
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* SCOPE 0: EDITABLE 3/F 熟包落貨表 (Baked Breads for 3/F ovens) */}
          {activeScope === 'BAKED' ? (
            (() => {
              const safeIdx = bakedDayIdx < computed.bakedDays.length ? bakedDayIdx : 0
              const curBd = computed.bakedDays[safeIdx]
              if (!curBd) {
                return <div className="p-8 text-center text-xs text-stone-500">暫無熟包落貨表資料</div>
              }
              const bShops = computed.bakedShopOrder
              const visibleBakedRows = curBd.rows.filter(
                (r) =>
                  (!searchTerm.trim() || r.name.toLowerCase().includes(searchTerm.trim().toLowerCase())) &&
                  (!changedOnly || r.hasChange),
              )
              const scaleBakedDay = (factor: number) => {
                setDraftInputs({})
                setOverrides((prev) => {
                  const next = { ...prev }
                  for (const br of curBd.rows) {
                    for (const sc of bShops) {
                      const scell = br.shops[sc]
                      if (!scell || scell.noInput || scell.baseQty <= 0) continue
                      const scaled = Math.max(0, Math.round(scell.baseQty * factor))
                      const k = `BAKED_${sc}`
                      const sMap = { ...(next[k] || {}) }
                      const dMap = { ...(sMap[curBd.iso] || {}) }
                      if (scaled === scell.baseQty) delete dMap[br.name]
                      else dMap[br.name] = scaled
                      sMap[curBd.iso] = dMap
                      next[k] = sMap
                    }
                  }
                  return next
                })
                const pct = Math.round((factor - 1) * 100)
                toast.info(`已將 ${curBd.shortDate} 3/F 熟包基準量調整 ${pct > 0 ? `+${pct}%` : `${pct}%`}`)
              }
              const resetBakedDay = () => {
                setDraftInputs({})
                setOverrides((prev) => {
                  const next = { ...prev }
                  for (const sc of bShops) {
                    const k = `BAKED_${sc}`
                    if (next[k]?.[curBd.iso]) {
                      const sMap = { ...next[k] }
                      delete sMap[curBd.iso]
                      next[k] = sMap
                    }
                  }
                  return next
                })
                toast.info(`已還原 ${curBd.shortDate} 3/F 熟包為常規數字`)
              }
              return (
                <div className="p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {computed.bakedDays.map((bd, idx) => {
                        const tooClose = bd.iso < leadTime.earliestBakedIso
                        const deadlineMd = shortMd(getNotifyDeadlineIso(bd.iso, 'baked'))
                        return (
                          <button
                            key={bd.iso}
                            type="button"
                            title={
                              tooClose
                                ? `3/F 熟包需至少 3 日備料（須於 ${deadlineMd} 13:00 前通知 3/F 秤粉）`
                                : `趕得切（須於 ${deadlineMd} 13:00 前通知 3/F 秤粉）`
                            }
                            onClick={() => setBakedDayIdx(idx)}
                            className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors ${
                              safeIdx === idx
                                ? 'bg-amber-700 text-white shadow-2xs'
                                : tooClose
                                  ? 'bg-rose-50 border border-rose-200 text-rose-800 hover:bg-rose-100'
                                  : 'bg-[#FAF8F5] border border-[#E7E1D8] text-stone-700 hover:bg-[#F2EADF]'
                            }`}
                          >
                            <span>
                              {bd.shortDate} ({bd.dowLabel})
                              {bd.holiday ? ` · ${bd.holiday}` : ''}
                            </span>
                            {tooClose && (
                              <AlertTriangle
                                className={`h-3 w-3 shrink-0 ${safeIdx === idx ? 'text-amber-200' : 'text-rose-600'}`}
                              />
                            )}
                            {bd.changedCount > 0 && (
                              <span className="rounded-full bg-violet-500 px-1.5 py-0.2 text-[10px] font-bold text-white tabular-nums">
                                {bd.changedCount}
                              </span>
                            )}
                          </button>
                        )
                      })}
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="text-stone-400">快速此日加減：</span>
                      <button
                        type="button"
                        onClick={() => scaleBakedDay(1.1)}
                        className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-emerald-700 hover:bg-emerald-50"
                      >
                        +10%
                      </button>
                      <button
                        type="button"
                        onClick={() => scaleBakedDay(1.2)}
                        className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-emerald-700 hover:bg-emerald-50"
                      >
                        +20%
                      </button>
                      <button
                        type="button"
                        onClick={() => scaleBakedDay(0.8)}
                        className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-rose-700 hover:bg-rose-50"
                      >
                        -20%
                      </button>
                      {curBd.changedCount > 0 && (
                        <button
                          type="button"
                          onClick={resetBakedDay}
                          className="rounded-lg border border-[#E7E1D8] bg-white px-2 py-0.5 font-semibold text-stone-600 hover:bg-stone-100"
                        >
                          還原此日
                        </button>
                      )}
                    </div>
                  </div>

                    {curBd.iso < leadTime.earliestBakedIso && (
                      <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 flex items-center gap-2 text-xs font-semibold text-rose-800">
                        <AlertTriangle className="h-4 w-4 text-rose-600 shrink-0" />
                        <span>
                          {curBd.shortDate} 少於 3/F 熟包 <strong>3 日備料期</strong>（原須於{' '}
                          {shortMd(getNotifyDeadlineIso(curBd.iso, 'baked'))} 13:00 前通知 3/F 秤粉；最早常規可改日期為{' '}
                          <strong>{shortMd(leadTime.earliestBakedIso)}</strong>，如需緊急加單請直接致電 3/F 確認）。
                        </span>
                      </div>
                    )}

                    <div className="rounded-2xl border border-[#E7E1D8] overflow-hidden">
                    <div className="px-4 py-2.5 bg-[#FAF8F5] border-b border-[#E7E1D8] flex items-center justify-between text-xs">
                      <span className="font-bold text-stone-900">
                        3/F 熟包落貨表 — {curBd.shortDate} ({curBd.dowLabel})（可直接修改，列印時會自動出 3/F 熟包單張）
                      </span>
                      <span className="font-bold text-amber-900 tabular-nums">
                        當日總計：{fmtNum(curBd.grandTotal)} 包
                      </span>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-left border-collapse text-xs">
                        <thead>
                          <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-600">
                            <th className="py-2.5 px-4 font-semibold min-w-[170px]">熟包項目 (包)</th>
                            {bShops.map((sc) => (
                              <th key={sc} className="py-2.5 px-2 text-center font-semibold min-w-[82px]">
                                {sc}
                              </th>
                            ))}
                            <th className="py-2.5 px-4 text-right font-bold text-amber-900 w-24">3/F 總計</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#E7E1D8]/60">
                          {visibleBakedRows.map((br, rIdx) => (
                            <tr key={br.name} className="hover:bg-[#FAF8F5]/60">
                              <td className="py-2 px-4 font-semibold text-stone-900">{br.name}</td>
                              {bShops.map((sc, cIdx) => {
                                const scell = br.shops[sc]
                                if (!scell || scell.noInput) {
                                  return (
                                    <td key={sc} className="py-1.5 px-1.5 text-center text-stone-300">
                                      —
                                    </td>
                                  )
                                }
                                const bucketKey = `BAKED_${sc}`
                                const draftKey = `${bucketKey}|${curBd.iso}|${br.name}`
                                const ovRaw = overrides[bucketKey]?.[curBd.iso]?.[br.name]
                                const displayVal =
                                  draftKey in draftInputs
                                    ? draftInputs[draftKey]
                                    : ovRaw !== undefined
                                      ? fmtNum(ovRaw)
                                      : fmtNum(scell.baseQty)
                                return (
                                  <td key={sc} className="py-1.5 px-1.5 text-center">
                                    <div className="flex flex-col items-center">
                                      <input
                                        type="text"
                                        inputMode="decimal"
                                        data-grid="special-baked"
                                        data-r={rIdx}
                                        data-c={cIdx}
                                        value={displayVal}
                                        placeholder="0"
                                        onFocus={(e) => e.currentTarget.select()}
                                        onBlur={() => clearDraftKey(bucketKey, curBd.iso, br.name)}
                                        onKeyDown={(e) =>
                                          handleExcelGridKeyDown(
                                            e,
                                            'special-baked',
                                            rIdx,
                                            cIdx,
                                            visibleBakedRows.length,
                                            bShops.length,
                                          )
                                        }
                                        onPaste={(e) => {
                                          const block = parseExcelClipboardBlock(
                                            e.clipboardData.getData('text'),
                                          )
                                          if (!block) return
                                          e.preventDefault()
                                          block.forEach((pRow, dr) => {
                                            const targetRow = visibleBakedRows[rIdx + dr]
                                            if (!targetRow) return
                                            pRow.forEach((pVal, dc) => {
                                              const targetShop = bShops[cIdx + dc]
                                              if (!targetShop) return
                                              const tCell = targetRow.shops[targetShop]
                                              if (!tCell || tCell.noInput) return
                                              setSpecialCell(
                                                `BAKED_${targetShop}`,
                                                curBd.iso,
                                                targetRow.name,
                                                tCell.baseQty,
                                                pVal,
                                                true,
                                              )
                                            })
                                          })
                                        }}
                                        onChange={(e) =>
                                          setSpecialCell(
                                            bucketKey,
                                            curBd.iso,
                                            br.name,
                                            scell.baseQty,
                                            e.target.value,
                                          )
                                        }
                                        className={`w-16 rounded-lg border px-1.5 py-1 text-center text-xs font-semibold tabular-nums focus:outline-none transition-colors ${
                                          scell.changed
                                            ? 'border-violet-600 bg-violet-50 text-violet-950 ring-2 ring-violet-200/80'
                                            : 'border-[#E7E1D8] bg-white text-stone-900 focus:border-amber-500'
                                        }`}
                                      />
                                      {scell.changed && (
                                        <span
                                          className={`mt-0.5 text-[10px] font-bold tabular-nums ${
                                            scell.diff > 0 ? 'text-emerald-700' : 'text-rose-600'
                                          }`}
                                        >
                                          原{fmtNum(scell.baseQty)} ({scell.diff > 0 ? `+${fmtNum(scell.diff)}` : fmtNum(scell.diff)})
                                        </span>
                                      )}
                                    </div>
                                  </td>
                                )
                              })}
                              <td
                                className={`py-2 px-4 text-right font-bold tabular-nums ${
                                  br.hasChange ? 'bg-amber-50 text-amber-950' : 'text-amber-900'
                                }`}
                              >
                                {fmtNum(br.total)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                        <tfoot>
                          <tr className="bg-[#FAF8F5] border-t-2 border-[#E7E1D8] font-bold text-stone-900">
                            <td className="py-2.5 px-4">各分店合計 (包)</td>
                            {bShops.map((sc) => (
                              <td key={sc} className="py-2.5 px-2 text-center tabular-nums">
                                {fmtNum(curBd.shopTotals[sc] || 0)}
                              </td>
                            ))}
                            <td className="py-2.5 px-4 text-right text-amber-800 tabular-nums">
                              {fmtNum(curBd.grandTotal)}
                            </td>
                          </tr>
                        </tfoot>
                      </table>
                    </div>
                  </div>
                </div>
              )
            })()
          ) : activeScope === '3F' ? (
            <div className="p-5 space-y-3">
              {/* Day / All-Days switcher for 3/F */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  {days.map((d, idx) => (
                    <button
                      key={d.iso}
                      type="button"
                      onClick={() => setKfDayTab(idx)}
                      className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors ${
                        kfDayTab === idx || (typeof kfDayTab === 'number' && kfDayTab >= days.length && idx === 0)
                          ? 'bg-amber-700 text-white shadow-2xs'
                          : 'bg-[#FAF8F5] border border-[#E7E1D8] text-stone-700 hover:bg-[#F2EADF]'
                      }`}
                    >
                      {d.shortDate} ({d.dowLabel}){d.holiday ? ` · ${d.holiday}` : ''}
                    </button>
                  ))}
                  {days.length > 1 && (
                    <button
                      type="button"
                      onClick={() => setKfDayTab('ALL')}
                      className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors ${
                        kfDayTab === 'ALL'
                          ? 'bg-stone-900 text-white shadow-2xs'
                          : 'bg-[#FAF8F5] border border-[#E7E1D8] text-stone-700 hover:bg-[#F2EADF]'
                      }`}
                    >
                      全期日期總覽
                    </button>
                  )}
                </div>
                <span className="text-[11px] text-stone-500">
                  與 Google Sheet 原表一致：甜1200g ÷12 · 朱古力布里歐 (kg) · 黃底為特別日改動
                </span>
              </div>

              <div className="rounded-2xl border border-[#E7E1D8] overflow-hidden">
                <div className="px-4 py-2.5 bg-[#FAF8F5] border-b border-[#E7E1D8] flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-xs font-bold text-stone-900">
                    <Calendar className="h-4 w-4 text-amber-700" />
                    {kfDayTab === 'ALL'
                      ? '3/F 麵團數量總表（全期 5 店合計）'
                      : (() => {
                          const dIdx = typeof kfDayTab === 'number' && kfDayTab < days.length ? kfDayTab : 0
                          const d = days[dIdx]
                          return `3/F 麵團數量表 — ${d?.shortDate} (${d?.dowLabel}) 各分店明細及總計`
                        })()}
                  </span>
                </div>
                <div className="max-h-[60vh] overflow-auto">
                  {kfDayTab === 'ALL' ? (
                    <table className="w-full text-left border-collapse text-xs">
                      <thead className="sticky top-0 z-10">
                        <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-600">
                          <th className="py-2.5 px-4 font-semibold">麵團項目</th>
                          {days.map((d) => (
                            <th key={d.iso} className="py-2 px-2.5 text-center tabular-nums">
                              {d.shortDate} ({d.dowLabel})
                            </th>
                          ))}
                          <th className="py-2.5 px-4 text-right font-bold">合計</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#E7E1D8]/60">
                        {computed.kfDoughRows.map((dr, i) => {
                          const showGrp = i === 0 || computed.kfDoughRows[i - 1].group !== dr.group
                          return (
                            <Fragment key={`all-${dr.group}-${dr.dough}`}>
                              {showGrp && (
                                <tr className="bg-[#F5F0E8]/80">
                                  <td colSpan={days.length + 2} className="py-1.5 px-4 text-[11px] font-bold text-amber-900">
                                    {dr.group}
                                  </td>
                                </tr>
                              )}
                              <tr className="hover:bg-[#FAF8F5]/60">
                                <td className="py-2 px-4 font-semibold text-stone-900">
                                  {dr.dough}
                                  {dr.unit && <span className="ml-1 text-[10px] text-stone-400">({dr.unit})</span>}
                                </td>
                                {dr.qtys.map((q, idx) => {
                                  const diff = Math.round((q - dr.baseQtys[idx]) * 100) / 100
                                  const chg = dr.changedDays[idx]
                                  return (
                                    <td
                                      key={days[idx].iso}
                                      className={`py-2 px-2.5 text-center tabular-nums font-semibold ${
                                        chg ? 'bg-amber-50 text-amber-950 font-bold' : 'text-stone-700'
                                      }`}
                                    >
                                      {q > 0 || chg ? fmtNum(q) : <span className="text-stone-300">—</span>}
                                      {chg && (
                                        <span className={`ml-1 text-[10px] ${diff > 0 ? 'text-emerald-700' : 'text-rose-600'}`}>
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
                            </Fragment>
                          )
                        })}
                      </tbody>
                    </table>
                  ) : (
                    (() => {
                      const dIdx = typeof kfDayTab === 'number' && kfDayTab < days.length ? kfDayTab : 0
                      return (
                        <table className="w-full text-left border-collapse text-xs">
                          <thead className="sticky top-0 z-10">
                            <tr className="bg-[#FAF8F5] border-b border-[#E7E1D8] text-stone-600">
                              <th className="py-2.5 px-4 font-semibold">麵團項目</th>
                              {sheet.shop_order.map((sc) => (
                                <th key={sc} className="py-2 px-2.5 text-center font-semibold">
                                  {sc}
                                </th>
                              ))}
                              <th className="py-2.5 px-4 text-right font-bold text-amber-900">3/F 總計</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#E7E1D8]/60">
                            {computed.kfDoughRows.map((dr, i) => {
                              const showGrp = i === 0 || computed.kfDoughRows[i - 1].group !== dr.group
                              const tot = dr.qtys[dIdx] ?? 0
                              const totDiff = Math.round((tot - (dr.baseQtys[dIdx] ?? 0)) * 100) / 100
                              const totChg = dr.changedDays[dIdx] ?? false
                              return (
                                <Fragment key={`day-${dr.group}-${dr.dough}`}>
                                  {showGrp && (
                                    <tr className="bg-[#F5F0E8]/80">
                                      <td colSpan={sheet.shop_order.length + 2} className="py-1.5 px-4 text-[11px] font-bold text-amber-900">
                                        {dr.group}
                                      </td>
                                    </tr>
                                  )}
                                  <tr className="hover:bg-[#FAF8F5]/60">
                                    <td className="py-2 px-4 font-semibold text-stone-900">
                                      {dr.dough}
                                      {dr.unit && <span className="ml-1 text-[10px] text-stone-400">({dr.unit})</span>}
                                    </td>
                                    {sheet.shop_order.map((sc) => {
                                      const v = dr.byShop[sc]?.[dIdx] ?? 0
                                      const b = dr.byShopBase[sc]?.[dIdx] ?? 0
                                      const chg = dr.byShopChanged[sc]?.[dIdx] ?? false
                                      const diff = Math.round((v - b) * 100) / 100
                                      return (
                                        <td
                                          key={sc}
                                          className={`py-2 px-2.5 text-center tabular-nums font-semibold ${
                                            chg ? 'bg-amber-50 text-amber-950 font-bold' : 'text-stone-700'
                                          }`}
                                        >
                                          {v > 0 || chg ? fmtNum(v) : <span className="text-stone-300">—</span>}
                                          {chg && (
                                            <span className={`ml-1 text-[10px] ${diff > 0 ? 'text-emerald-700' : 'text-rose-600'}`}>
                                              ({diff > 0 ? `+${fmtNum(diff)}` : fmtNum(diff)})
                                            </span>
                                          )}
                                        </td>
                                      )
                                    })}
                                    <td
                                      className={`py-2 px-4 text-right font-bold tabular-nums ${
                                        totChg ? 'bg-amber-100/70 text-amber-950' : 'text-amber-900'
                                      }`}
                                    >
                                      {tot > 0 || totChg ? fmtNum(tot) : '—'}
                                      {totChg && (
                                        <span className={`ml-1 text-[10px] ${totDiff > 0 ? 'text-emerald-700' : 'text-rose-600'}`}>
                                          ({totDiff > 0 ? `+${fmtNum(totDiff)}` : fmtNum(totDiff)})
                                        </span>
                                      )}
                                    </td>
                                  </tr>
                                </Fragment>
                              )
                            })}
                          </tbody>
                        </table>
                      )
                    })()
                  )}
                </div>
              </div>
            </div>
          ) : (
            /* SCOPE B: EDITABLE PER-SHOP SPECIAL DAY GRID */
            <div>
              {visibleShopRows.length === 0 ? (
                <div className="p-10 text-center text-xs text-stone-500">
                  {changedOnly ? '此分店暫時未有改動項目（按上方「只看已改」可顯示全部產品）。' : '找不到符合搜尋條件的產品。'}
                </div>
              ) : (
                <div className="max-h-[60vh] overflow-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead className="sticky top-0 z-20">
                      <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5] text-stone-600">
                        <th className="sticky left-0 z-30 bg-[#FAF8F5] py-3 px-4 w-20 font-semibold">SKU</th>
                        <th className="sticky left-20 z-30 bg-[#FAF8F5] py-3 px-3 min-w-[175px] border-r border-[#E7E1D8]/70 font-semibold">
                          項目
                        </th>
                        {days.map((d) => {
                          const tooClose = d.iso < leadTime.earliestShopIso
                          const deadlineMd = shortMd(getNotifyDeadlineIso(d.iso, 'shop'))
                          return (
                            <th
                              key={d.iso}
                              className={`py-2 px-2 text-center min-w-[110px] ${tooClose ? 'bg-rose-50/70' : ''}`}
                            >
                              <div className="font-bold text-stone-900 tabular-nums">
                                {d.shortDate} ({d.dowLabel})
                              </div>
                              {d.holiday && (
                                <div className="mt-0.5 inline-block rounded-full bg-rose-100 px-1.5 text-[10px] font-bold text-rose-700">
                                  紅日 · {d.holiday}
                                </div>
                              )}
                              <div
                                title={
                                  tooClose
                                    ? `分店麵團需 5 日流程（原須於 ${deadlineMd} 13:00 前通知 3/F 秤粉，最早常規可改日為 ${shortMd(leadTime.earliestShopIso)}）`
                                    : `須於 ${deadlineMd} 13:00 前通知 3/F 秤粉（5 日流程）`
                                }
                                className={`mt-0.5 text-[9.5px] font-bold ${
                                  tooClose ? 'text-rose-700' : 'text-emerald-700'
                                }`}
                              >
                                {tooClose ? '⚠ 少於5日備料' : `${deadlineMd} 13:00前通知`}
                              </div>
                              <select
                                value={d.tplKey}
                                onChange={(e) =>
                                  setDayTemplates((prev) => ({ ...prev, [d.iso]: e.target.value }))
                                }
                                title="揀呢日預設跟邊個星期嘅數量開始改"
                                className="mt-1 w-full rounded-md border border-[#E7E1D8] bg-white px-1 py-0.5 text-[10px] font-medium text-stone-600 focus:border-amber-500 focus:outline-none"
                              >
                                {TEMPLATE_OPTIONS.map((opt) => (
                                  <option key={opt.key} value={opt.key}>
                                    {opt.label}
                                  </option>
                                ))}
                              </select>
                            </th>
                          )
                        })}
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
                          {row.cells.map((cell, cIdx) => {
                            const draftKey = `${activeScope}|${cell.iso}|${row.key}`
                            const ovRaw = overrides[activeScope]?.[cell.iso]?.[row.key]
                            const displayVal =
                              draftKey in draftInputs
                                ? draftInputs[draftKey]
                                : ovRaw !== undefined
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
                                    onBlur={() => clearDraftKey(activeScope, cell.iso, row.key)}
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
                                            true,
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
                                        : 'border-[#E7E1D8] bg-white text-stone-900 focus:border-amber-500'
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
                          <td colSpan={2} className="py-2.5 px-4">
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
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
