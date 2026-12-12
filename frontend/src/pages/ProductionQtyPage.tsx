import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  History,
  Layers,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { DoughImpactRow, ProductionCellEditDiff } from '../types'

type ViewMode = 'shop' | 'product' | 'baked' | 'mentaiko'

const WEEKDAY_KEYS = [
  { key: 'mon', label: '一' },
  { key: 'tue', label: '二' },
  { key: 'wed', label: '三' },
  { key: 'thu', label: '四' },
  { key: 'fri', label: '五' },
  { key: 'sat', label: '六' },
  { key: 'sun', label: '日/假' },
]

export function ProductionQtyPage({ sourceLabel = '管理層' }: { sourceLabel?: string }) {
  const qc = useQueryClient()
  const [viewMode, setViewMode] = useState<ViewMode>('shop')
  const [activeShop, setActiveShop] = useState<string>('WC')
  const [showRainCols, setShowRainCols] = useState<boolean>(false)
  const [searchTerm, setSearchTerm] = useState<string>('')
  const [selectedProductSku, setSelectedProductSku] = useState<string>('A001')

  // Pending inline cell edits: key = `${sheet_tab}!${cell_a1}` -> value
  const [pendingMap, setPendingMap] = useState<Record<string, { sheet_tab: string; cell_a1: string; new_value: string }>>({})

  // Mom AI Instruction box
  const [momText, setMomText] = useState('')
  const [confirmModal, setConfirmModal] = useState<{
    engine?: string
    note: string
    edits: ProductionCellEditDiff[]
    doughImpacts: DoughImpactRow[]
    warnings: string[]
  } | null>(null)

  const [historyOpen, setHistoryOpen] = useState(false)
  const [toast, setToast] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)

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
    mutationFn: () => api.parseMomInstruction(momText, activeShop),
    onSuccess: (res) => {
      setConfirmModal({
        engine: res.engine,
        note: momText.trim(),
        edits: res.edits,
        doughImpacts: res.dough_impacts,
        warnings: res.warnings,
      })
    },
    onError: (err) => {
      setToast({ type: 'err', text: `解析失敗：${err instanceof Error ? err.message : String(err)}` })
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
      setToast({ type: 'err', text: `預覽失敗：${err instanceof Error ? err.message : String(err)}` })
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
      setMomText('')
      setToast({
        type: 'ok',
        text: `已安全更新 ${res.updated_cells} 個儲存格至《分店熟包落貨表_v3》（批次 #${res.batch_id}，隨時可一鍵還原）`,
      })
      qc.invalidateQueries({ queryKey: ['production-qty-sheet'] })
      qc.invalidateQueries({ queryKey: ['production-qty-audit'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
    onError: (err) => {
      setToast({ type: 'err', text: `寫入失敗：${err instanceof Error ? err.message : String(err)}` })
    },
  })

  const undoMut = useMutation({
    mutationFn: api.undoProductionBatch,
    onSuccess: (res) => {
      setToast({ type: 'ok', text: `已還原批次 #${res.batch_id}（共恢復 ${res.restored_cells} 個儲存格）` })
      qc.invalidateQueries({ queryKey: ['production-qty-sheet'] })
      qc.invalidateQueries({ queryKey: ['production-qty-audit'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
    onError: (err) => {
      setToast({ type: 'err', text: `還原失敗：${err instanceof Error ? err.message : String(err)}` })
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

  const pendingCount = Object.keys(pendingMap).length

  // All unique products across shops for Cross-Shop Product Comparison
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
    <div className="space-y-6 pb-16">
      {/* Header */}
      <div className="rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-[0_2px_10px_rgba(28,25,23,0.03)]">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100/80 px-3 py-1 text-[11px] font-bold text-amber-900">
                <SlidersHorizontal className="h-3.5 w-3.5" />
                分店熟包落貨表_v3 即時同步
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 text-[11px] font-bold text-emerald-700">
                <ShieldCheck className="h-3.5 w-3.5" />
                公式安全保護（自動鎖定麵團及 Total 公式）
              </span>
            </div>
            <h1 className="mt-2 text-2xl font-bold tracking-tight text-stone-900">
              分店熟包落貨表管理
            </h1>
            <p className="mt-1 text-sm text-stone-500">
              貼上{sourceLabel}指示即可一鍵轉換為精準儲存格修改，寫入前即時預覽《麵團數量表》變動，並支援一鍵還原。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setHistoryOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
            >
              <History className="h-3.5 w-3.5 text-amber-700" />
              修改紀錄 / 還原
            </button>
            <button
              type="button"
              onClick={async () => {
                await api.getProductionSheet(true)
                refetch()
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? 'animate-spin text-amber-600' : ''}`} />
              重新載入
            </button>
            {sheet?.sheet_url && (
              <a
                href={sheet.sheet_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
              >
                開啟原表
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            )}
          </div>
        </div>
      </div>

      {toast && (
        <div
          className={`rounded-2xl border px-4 py-3 text-xs font-semibold flex items-center justify-between ${
            toast.type === 'ok'
              ? 'border-emerald-200 bg-emerald-50 text-emerald-900'
              : 'border-rose-200 bg-rose-50 text-rose-900'
          }`}
        >
          <span className="inline-flex items-center gap-2">
            {toast.type === 'ok' ? <CheckCircle2 className="h-4 w-4" /> : <AlertTriangle className="h-4 w-4" />}
            {toast.text}
          </span>
          <button type="button" onClick={() => setToast(null)} className="opacity-60 hover:opacity-100">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {/* Paste Mom's Instruction AI Card */}
      <div className="rounded-3xl border border-amber-200/90 bg-gradient-to-br from-white via-amber-50/30 to-amber-50/70 p-5 shadow-[0_2px_10px_rgba(180,83,9,0.05)]">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-amber-100 text-amber-800">
              <Sparkles className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-sm font-bold text-stone-900">
                貼上{sourceLabel}指示（AI 快速修改落貨量）
              </h2>
              <p className="text-[11px] text-stone-500">
                支援廣東話/中文/英文、單店或「全線分店」、星期範圍（「星期一至五」「六日」「大雨」）與增減指令
              </p>
            </div>
          </div>
          <span className="rounded-full bg-white border border-amber-200 px-2.5 py-0.5 text-[10px] font-bold text-amber-800">
            {sheet?.gemini_ready ? `${sheet.gemini_model || 'gemini-4-hydrogen'} + 本地驗證` : '智慧廣東話本地解析引擎'}
          </span>
        </div>

        <div className="flex flex-col sm:flex-row gap-3">
          <textarea
            rows={2}
            value={momText}
            onChange={(e) => setMomText(e.target.value)}
            placeholder="例：灣仔經典牛角星期六日改做24個，朱古力酥星期一至五減2個，太古原味比高全部加3"
            className="flex-1 rounded-2xl border border-[#E7E1D8] bg-white px-4 py-2.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-amber-500 focus:outline-none"
          />
          <button
            type="button"
            disabled={!momText.trim() || parseMut.isPending || !sheet}
            onClick={() => parseMut.mutate()}
            className="sm:w-44 inline-flex items-center justify-center gap-2 rounded-2xl bg-amber-700 px-4 py-3 text-sm font-bold text-white shadow-xs hover:bg-amber-800 disabled:opacity-40 transition-colors"
          >
            {parseMut.isPending ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            解析並預覽變更
          </button>
        </div>
      </div>

      {/* Loading / Error State */}
      {isLoading && (
        <div className="rounded-3xl border border-[#E7E1D8] bg-white p-12 text-center text-sm text-stone-400">
          正在從 Google Sheets 讀取《分店熟包落貨表_v3》…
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
        <div className="rounded-3xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_4px_rgba(28,25,23,0.03)]">
          {/* View Mode Bar */}
          <div className="px-6 py-4 border-b border-[#E7E1D8] bg-[#FAF8F5]/70 flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex rounded-xl border border-[#E7E1D8] bg-white p-1">
              {[
                { id: 'shop' as const, label: '按分店編輯' },
                { id: 'product' as const, label: '跨 5 店單品對比' },
                { id: 'baked' as const, label: '熟包落貨表' },
                { id: 'mentaiko' as const, label: '明太子蒜球 (自動公式)' },
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setViewMode(m.id)}
                  className={`rounded-lg px-3.5 py-1.5 text-xs font-bold transition-colors ${
                    viewMode === m.id
                      ? 'bg-[#F3ECE1] text-stone-900'
                      : 'text-stone-500 hover:text-stone-800'
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>

            {viewMode === 'shop' && (
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex items-center gap-1.5 text-xs font-semibold text-stone-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={showRainCols}
                    onChange={(e) => setShowRainCols(e.target.checked)}
                    className="accent-amber-700"
                  />
                  顯示「大雨」欄位
                </label>
                <input
                  type="text"
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  placeholder="搜尋 SKU / 產品 / 麵團…"
                  className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs text-stone-800 focus:outline-none focus:border-amber-500"
                />
              </div>
            )}
          </div>

          {/* VIEW 1: SHOP GRID */}
          {viewMode === 'shop' && activeShopData && (
            <div>
              {/* Shop Selector Strip */}
              <div className="px-6 py-3 border-b border-[#E7E1D8] flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-1.5">
                  {sheet.shop_order.map((sc) => {
                    const pendingInShop = Object.values(pendingMap).filter((p) => p.sheet_tab === sc).length
                    return (
                      <button
                        key={sc}
                        type="button"
                        onClick={() => setActiveShop(sc)}
                        className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-bold transition-colors ${
                          activeShop === sc
                            ? 'bg-stone-900 text-white'
                            : 'bg-[#FAF8F5] text-stone-600 hover:bg-stone-200/70'
                        }`}
                      >
                        <span>{sheet.shops[sc].shop_label}</span>
                        {pendingInShop > 0 && (
                          <span className="rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] text-white tabular-nums">
                            {pendingInShop}
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
                <span className="text-xs text-stone-400 tabular-nums">
                  共 {activeShopData.products.length} 項產品 · 生效日期：{activeShopData.effective_date || '今天'}
                </span>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-[#E7E1D8] bg-[#FAF8F5]/60 text-stone-500 font-semibold">
                      <th className="py-3 px-4 w-20">SKU</th>
                      <th className="py-3 px-3 min-w-[155px]">項目</th>
                      <th className="py-3 px-3 w-28">麵團</th>
                      {visibleColumns.map((col) => (
                        <th
                          key={col.key}
                          className={`py-3 px-2 text-center min-w-[68px] ${
                            col.is_rain ? 'bg-sky-50/50 text-sky-700' : ''
                          }`}
                        >
                          {col.label}
                        </th>
                      ))}
                      <th className="py-3 px-4 text-right w-20">週總量</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E1D8]/60">
                    {filteredShopProducts.map((prod) => (
                      <tr key={`${prod.row_num}-${prod.sku}`} className="hover:bg-[#FAF8F5]/50">
                        <td className="py-2 px-4 font-mono font-semibold text-stone-600">{prod.sku}</td>
                        <td className="py-2 px-3 font-semibold text-stone-900">{prod.name}</td>
                        <td className="py-2 px-3 text-[11px] text-stone-500">{prod.dough_name || '—'}</td>
                        {visibleColumns.map((col) => {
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
                                type="number"
                                min={0}
                                step="any"
                                disabled={cell.locked}
                                value={displayVal}
                                onChange={(e) =>
                                  handleCellChange(activeShop, cell.a1, cell.value, e.target.value)
                                }
                                className={`w-14 rounded-lg border px-1.5 py-1 text-center text-xs font-semibold tabular-nums focus:outline-none transition-colors ${
                                  cell.locked
                                    ? 'bg-stone-100 text-stone-400 border-stone-200 cursor-not-allowed'
                                    : isDirty
                                    ? 'border-amber-500 bg-amber-50 text-amber-950 ring-2 ring-amber-200'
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
              <div className="border-t border-[#E7E1D8] bg-[#FAF8F5]/60 p-5">
                <div className="flex items-center gap-2 mb-3">
                  <Layers className="h-4 w-4 text-amber-700" />
                  <h3 className="text-xs font-bold text-stone-800">
                    {activeShopData.shop_label} 即時《麵團數量表》匯總（與試算表 SUMIF 同步）
                  </h3>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5">
                  {activeShopData.dough_totals.map((d) => (
                    <div key={d.dough_name} className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs">
                      <div className="flex items-center justify-between font-bold text-stone-900">
                        <span className="truncate">{d.dough_name}</span>
                        <span className="text-amber-800 tabular-nums">{d.weekly_total}/週</span>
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
            <div className="p-6 space-y-4">
              <div className="flex flex-wrap items-center gap-3">
                <label className="text-xs font-bold text-stone-700">選擇單品橫向對比 5 店：</label>
                <select
                  value={selectedProductSku}
                  onChange={(e) => setSelectedProductSku(e.target.value)}
                  className="rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-900 min-w-[260px]"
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
                    {sheet.shop_order.map((sc) => {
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
                        <tr key={sc} className="hover:bg-[#FAF8F5]/50">
                          <td className="py-2.5 px-4 font-bold text-stone-900">{sheet.shops[sc].shop_label}</td>
                          {WEEKDAY_KEYS.map((w) => {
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
                                  type="number"
                                  min={0}
                                  disabled={cell.locked}
                                  value={displayVal}
                                  onChange={(e) => handleCellChange(sc, cell.a1, cell.value, e.target.value)}
                                  className={`w-14 rounded-lg border px-1.5 py-1 text-center text-xs font-semibold tabular-nums focus:outline-none ${
                                    pending !== undefined
                                      ? 'border-amber-500 bg-amber-50 text-amber-950 ring-2 ring-amber-200'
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

          {/* VIEW 3: 熟包落貨表 */}
          {viewMode === 'baked' && (
            <div className="p-6 grid grid-cols-1 lg:grid-cols-2 gap-5">
              {sheet.baked_dispatch.map((block) => (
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
                        {block.items.map((item) => (
                          <tr key={item.row_num}>
                            <td className="py-1.5 px-3 font-medium text-stone-800">{item.name}</td>
                            {block.shops.map((sc) => {
                              const cell = item.cells[sc]
                              const pKey = `熟包落貨表!${cell.a1}`
                              const pending = pendingMap[pKey]
                              const val =
                                pending !== undefined
                                  ? pending.new_value
                                  : cell.value === null
                                  ? ''
                                  : String(cell.value)
                              return (
                                <td key={sc} className="py-1 px-1 text-center">
                                  {cell.raw.toLowerCase() === 'no input' && pending === undefined ? (
                                    <span className="text-[10px] text-stone-300">—</span>
                                  ) : (
                                    <input
                                      type="number"
                                      min={0}
                                      disabled={cell.locked}
                                      value={val}
                                      onChange={(e) =>
                                        handleCellChange('熟包落貨表', cell.a1, cell.value, e.target.value)
                                      }
                                      className={`w-12 rounded-md border px-1 py-0.5 text-center text-xs tabular-nums ${
                                        pending !== undefined
                                          ? 'border-amber-500 bg-amber-50 font-bold text-amber-950'
                                          : 'border-[#E7E1D8] bg-white text-stone-800'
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
            <div className="p-6 space-y-4">
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-2.5 text-xs text-emerald-900">
                此分頁 100% 由各分店頁公式自動計算（修改 WC / HKU / JD / TW / TKS 後會即時連動更新）。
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
        </div>
      )}

      {/* Sticky Unsaved Changes Bar */}
      {pendingCount > 0 && (
        <div className="fixed bottom-5 left-1/2 -translate-x-1/2 z-40 flex items-center gap-4 rounded-2xl border border-amber-300 bg-stone-900 px-5 py-3 text-white shadow-xl">
          <span className="text-xs font-semibold tabular-nums">
            已修改 <strong className="text-amber-400">{pendingCount}</strong> 個儲存格（尚未寫入 Google Sheet）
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
            className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-amber-500"
          >
            <Save className="h-3.5 w-3.5" />
            預覽麵團影響並寫入
          </button>
        </div>
      )}

      {/* Diff + Dough Impact Confirmation Modal */}
      {confirmModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/50 backdrop-blur-xs p-4"
          onClick={() => setConfirmModal(null)}
        >
          <div
            className="w-full max-w-3xl max-h-[88vh] overflow-y-auto rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-2xl space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-lg font-bold text-stone-900">確認寫入變更預覽</h3>
                <p className="text-xs text-stone-500 mt-0.5">
                  僅透過 <code className="font-mono">values.batchUpdate</code> 寫入以下數值儲存格，100% 不會動到任何試算表公式。
                </p>
              </div>
              <button type="button" onClick={() => setConfirmModal(null)} className="text-stone-400 hover:text-stone-800">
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

            {/* Diff Table */}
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
                            className="text-stone-400 hover:text-rose-600"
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
                未解析出需要更改的儲存格（可能數值與現時相同，或請補充更明確的分店/產品名稱）。
              </div>
            )}

            {/* Live Dough Impact */}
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
                      className="rounded-xl bg-white border border-sky-100 px-3 py-2 text-xs flex items-center justify-between"
                    >
                      <span className="font-semibold text-stone-800">
                        {imp.shop_code} · {imp.dough_name} ({imp.day_label})
                      </span>
                      <span className="tabular-nums font-bold">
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

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setConfirmModal(null)}
                className="rounded-xl border border-[#E7E1D8] px-4 py-2 text-xs font-semibold text-stone-600 hover:bg-stone-50"
              >
                返回修改
              </button>
              <button
                type="button"
                disabled={confirmModal.edits.length === 0 || applyMut.isPending}
                onClick={() =>
                  applyMut.mutate({ edits: confirmModal.edits, note: confirmModal.note })
                }
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-5 py-2 text-xs font-bold text-white hover:bg-amber-800 disabled:opacity-40"
              >
                <CheckCircle2 className="h-4 w-4" />
                {applyMut.isPending
                  ? '寫入中…'
                  : `確認寫入 ${confirmModal.edits.length} 個儲存格`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Audit History + 1-Click Undo Drawer */}
      {historyOpen && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-stone-900/40 backdrop-blur-xs"
          onClick={() => setHistoryOpen(false)}
        >
          <div
            className="w-full max-w-lg bg-white h-full overflow-y-auto p-6 shadow-2xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[#E7E1D8] pb-4">
              <div>
                <h3 className="text-base font-bold text-stone-900">落貨表修改紀錄與一鍵還原</h3>
                <p className="text-xs text-stone-500">每次寫入均自動保存修改前數值，隨時可恢復原狀</p>
              </div>
              <button type="button" onClick={() => setHistoryOpen(false)} className="text-stone-400 hover:text-stone-800">
                <X className="h-5 w-5" />
              </button>
            </div>

            {auditData?.batches.length ? (
              <div className="space-y-3">
                {auditData.batches.map((b) => (
                  <div
                    key={b.batch_id}
                    className={`rounded-2xl border p-4 space-y-2.5 ${
                      b.rolled_back ? 'border-stone-200 bg-stone-50/70 opacity-70' : 'border-[#E7E1D8] bg-white'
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
                          className="inline-flex items-center gap-1 rounded-xl border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] font-bold text-amber-900 hover:bg-amber-100 shrink-0"
                        >
                          <RotateCcw className="h-3 w-3" />
                          一鍵還原
                        </button>
                      )}
                    </div>

                    <div className="space-y-1 border-t border-[#E7E1D8]/60 pt-2 text-[11px]">
                      {b.changes.slice(0, 8).map((c, i) => (
                        <div key={i} className="flex items-center justify-between text-stone-600">
                          <span className="truncate">
                            <strong className="font-mono">{c.sheet_tab}!{c.cell_a1}</strong> {c.product_name} ({c.day_label})
                          </span>
                          <span className="tabular-nums font-semibold shrink-0 ml-2">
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
          </div>
        </div>
      )}
    </div>
  )
}
