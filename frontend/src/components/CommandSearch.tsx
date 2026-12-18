import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import {
  ArrowRight,
  BarChart3,
  Cake,
  CornerDownLeft,
  FileSpreadsheet,
  Inbox,
  LayoutDashboard,
  Loader2,
  Package,
  Search,
  Settings,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { OrderRecord } from '../types'

interface CommandSearchProps {
  open: boolean
  isKitchenOnly?: boolean
  onClose: () => void
  onSelectOrder: (order: OrderRecord) => void
}

interface PageShortcut {
  to: string
  label: string
  hint: string
  keywords: string
  icon: typeof LayoutDashboard
}

const PAGE_SHORTCUTS: PageShortcut[] = [
  { to: '/', label: '營運總覽', hint: '今日摘要、未來 7 日單量與分店分佈', keywords: 'dashboard home 首頁 總覽', icon: LayoutDashboard },
  { to: '/orders', label: 'Shopify 訂單', hint: '今日 / 明天 / 未付款 / 待核對訂單', keywords: 'orders shopify zapiet 訂單 廚房', icon: Package },
  { to: '/inbox', label: 'AI 統一收件箱', hint: '電郵、WhatsApp 查詢與 AI 草稿', keywords: 'inbox gmail whatsapp ai 收件箱 客服', icon: Inbox },
  { to: '/m18', label: 'M18 每日匯出', hint: '5 店 × 3 類出貨表 Excel 匯出', keywords: 'm18 export excel csv 出貨', icon: FileSpreadsheet },
  { to: '/forecast', label: '生產預測工作室', hint: '多月平均銷售與建議產量對比', keywords: 'forecast prediction 預測 產量', icon: BarChart3 },
  { to: '/production-qty', label: '分店熟包落貨表', hint: '即時編輯落貨量與麵團變動預覽', keywords: 'production qty sheet 落貨 麵團', icon: SlidersHorizontal },
  { to: '/settings', label: 'SKU 與設定', hint: 'SKU 中英文對照表與操作日誌', keywords: 'settings sku audit 設定 字典', icon: Settings },
]

type PaletteItem =
  | { kind: 'page'; page: PageShortcut }
  | { kind: 'order'; order: OrderRecord }

function paymentLabel(status: string): { text: string; cls: string } {
  const up = (status || '').toUpperCase()
  if (up === 'PAID') return { text: '已付款', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' }
  if (up === 'PENDING') return { text: '未付款', cls: 'bg-rose-50 text-rose-700 border-rose-200' }
  if (up === 'REFUNDED') return { text: '已退款', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
  return { text: up || '—', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
}

export function CommandSearch({
  open,
  isKitchenOnly = false,
  onClose,
  onSelectOrder,
}: CommandSearchProps) {
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [debouncedQ, setDebouncedQ] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const listRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) {
      setQ('')
      setDebouncedQ('')
      setActiveIndex(0)
      return
    }
    const timer = window.setTimeout(() => {
      setDebouncedQ(q.trim())
    }, 180)
    return () => window.clearTimeout(timer)
  }, [open, q])

  const { data, isFetching } = useQuery({
    queryKey: ['quick-search', debouncedQ],
    queryFn: () => api.listOrders({ slice: 'all', q: debouncedQ, limit: 10 }),
    enabled: open && debouncedQ.length >= 1,
  })

  const matchingPages = useMemo(() => {
    const allowed = isKitchenOnly
      ? PAGE_SHORTCUTS.filter((p) => p.to === '/orders')
      : PAGE_SHORTCUTS
    const term = q.trim().toLowerCase()
    if (!term) return allowed
    return allowed.filter(
      (p) =>
        p.label.toLowerCase().includes(term) ||
        p.hint.toLowerCase().includes(term) ||
        p.keywords.toLowerCase().includes(term),
    )
  }, [isKitchenOnly, q])

  const items: PaletteItem[] = useMemo(() => {
    const list: PaletteItem[] = []
    if (debouncedQ.length >= 1) {
      for (const order of data?.orders || []) {
        list.push({ kind: 'order', order })
      }
      for (const page of matchingPages.slice(0, 3)) {
        list.push({ kind: 'page', page })
      }
    } else {
      for (const page of matchingPages) {
        list.push({ kind: 'page', page })
      }
    }
    return list
  }, [data?.orders, debouncedQ, matchingPages])

  useEffect(() => {
    setActiveIndex(0)
  }, [debouncedQ, items.length])

  const activateItem = (item: PaletteItem) => {
    if (item.kind === 'order') {
      onSelectOrder(item.order)
    } else {
      navigate(item.page.to)
    }
    onClose()
  }

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
      } else if (e.key === 'ArrowDown') {
        e.preventDefault()
        setActiveIndex((prev) => (items.length ? (prev + 1) % items.length : 0))
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setActiveIndex((prev) => (items.length ? (prev - 1 + items.length) % items.length : 0))
      } else if (e.key === 'Enter' && items[activeIndex]) {
        e.preventDefault()
        activateItem(items[activeIndex])
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, items, activeIndex])

  useEffect(() => {
    const el = listRef.current?.querySelector<HTMLElement>(`[data-palette-idx="${activeIndex}"]`)
    el?.scrollIntoView({ block: 'nearest' })
  }, [activeIndex])

  if (!open) return null

  const ordersCount = debouncedQ.length >= 1 ? (data?.orders.length ?? 0) : 0
  const showEmptySearch = debouncedQ.length >= 1 && !isFetching && items.length === 0

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-stone-950/35 pt-[10vh] sm:pt-[12vh] px-4 backdrop-blur-[2px] animate-fade-in"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="快速搜尋"
        onClick={(e) => e.stopPropagation()}
        className="relative z-10 w-full max-w-xl overflow-hidden rounded-2xl border border-[#E7E1D8] bg-white shadow-2xl animate-scale-in"
      >
        {/* Input Bar */}
        <div className="flex items-center gap-3 border-b border-[#E7E1D8] px-4 py-3.5">
          {isFetching ? (
            <Loader2 className="h-4.5 w-4.5 animate-spin text-amber-700 shrink-0" />
          ) : (
            <Search className="h-4.5 w-4.5 text-amber-700 shrink-0" />
          )}
          <input
            autoFocus
            type="text"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="搜尋訂單編號 (#12573)、SKU、生日牌、電話，或跳轉頁面…"
            className="w-full text-sm text-stone-900 placeholder:text-stone-400 focus:outline-none"
          />
          {q && (
            <button
              type="button"
              onClick={() => setQ('')}
              className="rounded-lg px-2 py-1 text-[11px] font-medium text-stone-400 hover:bg-stone-100 hover:text-stone-700"
            >
              清除
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            aria-label="關閉搜尋"
            className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Results List */}
        <div ref={listRef} className="max-h-[60vh] overflow-y-auto py-2">
          {showEmptySearch ? (
            <div className="px-6 py-10 text-center space-y-1">
              <p className="text-sm font-semibold text-stone-700">找不到符合「{debouncedQ}」的結果</p>
              <p className="text-xs text-stone-400">可嘗試輸入訂單數字、產品名稱、電話後 8 位或 SKU</p>
            </div>
          ) : (
            <>
              {debouncedQ.length >= 1 && ordersCount > 0 && (
                <div className="px-4 pt-1 pb-1.5 text-[11px] font-semibold text-stone-400">
                  相關訂單（{ordersCount}）
                </div>
              )}

              {debouncedQ.length === 0 && (
                <div className="px-4 pt-1 pb-1.5 text-[11px] font-semibold text-stone-400">
                  快速前往頁面
                </div>
              )}

              {items.map((item, idx) => {
                const isSelected = idx === activeIndex
                const showPageDivider =
                  debouncedQ.length >= 1 &&
                  item.kind === 'page' &&
                  idx === ordersCount &&
                  ordersCount > 0

                if (item.kind === 'order') {
                  const order = item.order
                  const pay = paymentLabel(order.payment_status)
                  return (
                    <button
                      key={`order-${order.shopify_order_id}`}
                      data-palette-idx={idx}
                      type="button"
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => activateItem(item)}
                      className={`w-full text-left px-4 py-2.5 flex items-start justify-between gap-3 transition-colors ${
                        isSelected ? 'bg-[#F5F0E8]' : 'hover:bg-[#FAF8F5]'
                      }`}
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-bold text-stone-900 tabular-nums">
                            {order.order_name}
                          </span>
                          <span className="text-xs font-medium text-stone-500 tabular-nums">
                            {order.pickup_date || '未指定日期'}
                          </span>
                          <span className="rounded-full border border-[#E7E1D8] bg-white px-2 py-0.5 text-[11px] font-medium text-stone-700">
                            {order.shop_label}
                          </span>
                        </div>
                        <p className="text-xs text-stone-500 truncate">
                          {order.display_items.replace(/\n/g, ' · ')}
                        </p>
                        {order.birthday_plate && (
                          <p className="inline-flex items-center gap-1 text-xs font-medium text-amber-800 truncate max-w-full">
                            <Cake className="h-3 w-3 shrink-0" />
                            <span className="truncate">{order.birthday_plate}</span>
                          </p>
                        )}
                      </div>
                      <span
                        className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${pay.cls}`}
                      >
                        {pay.text}
                      </span>
                    </button>
                  )
                }

                const Icon = item.page.icon
                return (
                  <div key={`page-${item.page.to}`}>
                    {showPageDivider && (
                      <div className="mt-1 border-t border-[#E7E1D8]/70 px-4 pt-2.5 pb-1 text-[11px] font-semibold text-stone-400">
                        功能頁面
                      </div>
                    )}
                    <button
                      data-palette-idx={idx}
                      type="button"
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => activateItem(item)}
                      className={`w-full text-left px-4 py-2.5 flex items-center justify-between gap-3 transition-colors ${
                        isSelected ? 'bg-[#F5F0E8]' : 'hover:bg-[#FAF8F5]'
                      }`}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <span
                          className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border ${
                            isSelected
                              ? 'border-amber-300 bg-white text-amber-800'
                              : 'border-[#E7E1D8] bg-[#FAF8F5] text-stone-500'
                          }`}
                        >
                          <Icon className="h-4 w-4" />
                        </span>
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-stone-900">{item.page.label}</div>
                          <div className="text-[11px] text-stone-500 truncate">{item.page.hint}</div>
                        </div>
                      </div>
                      <ArrowRight
                        className={`h-3.5 w-3.5 shrink-0 transition-opacity ${
                          isSelected ? 'text-amber-700 opacity-100' : 'text-stone-300 opacity-0'
                        }`}
                      />
                    </button>
                  </div>
                )
              })}
            </>
          )}
        </div>

        {/* Footer Hint */}
        <div className="flex items-center justify-between border-t border-[#E7E1D8]/80 bg-[#FAF8F5] px-4 py-2 text-[11px] text-stone-400">
          <div className="flex items-center gap-3">
            <span className="inline-flex items-center gap-1">
              <kbd className="rounded border border-[#E7E1D8] bg-white px-1 py-0.5 text-[10px] font-semibold text-stone-500">
                ↑↓
              </kbd>
              選擇
            </span>
            <span className="inline-flex items-center gap-1">
              <kbd className="inline-flex items-center rounded border border-[#E7E1D8] bg-white px-1 py-0.5 text-[10px] font-semibold text-stone-500">
                <CornerDownLeft className="h-2.5 w-2.5" />
              </kbd>
              開啟
            </span>
            <span className="inline-flex items-center gap-1">
              <kbd className="rounded border border-[#E7E1D8] bg-white px-1 py-0.5 text-[10px] font-semibold text-stone-500">
                Esc
              </kbd>
              關閉
            </span>
          </div>
          <span>輸入任何訂單關鍵字即時搜尋</span>
        </div>
      </div>
    </div>
  )
}
