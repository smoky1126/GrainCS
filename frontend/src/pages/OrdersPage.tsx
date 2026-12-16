import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import {
  AlertCircle,
  CalendarDays,
  Check,
  ChevronDown,
  ChevronUp,
  FileDown,
  Flame,
  LayoutGrid,
  List,
  Moon,
  RefreshCw,
  Search,
  X,
} from 'lucide-react'
import { api, shopBadgeClasses, shopDotColor } from '../api'
import { OrderCard } from '../components/OrderCard'
import type { MeResponse, OrderRecord, OrderSlice } from '../types'

interface OrdersPageProps {
  me: MeResponse
  refDate: string
  onRefDateChange: (d: string) => void
  onSelectOrder: (order: OrderRecord) => void
}

const SLICE_TABS: { key: OrderSlice; label: string }[] = [
  { key: 'today', label: '今日' },
  { key: 'tomorrow', label: '明天' },
  { key: 'upcoming', label: '今日及之後' },
  { key: 'unpaid', label: '未付款' },
  { key: 'all', label: '所有訂單' },
]

export function OrdersPage({ me, refDate, onRefDateChange, onSelectOrder }: OrdersPageProps) {
  const qc = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const initialSlice = (searchParams.get('slice') as OrderSlice) || 'today'
  const initialShop = searchParams.get('shop') || ''

  const [slice, setSlice] = useState<OrderSlice>(
    SLICE_TABS.some((t) => t.key === initialSlice) ? initialSlice : 'today',
  )
  const [shopFilter, setShopFilter] = useState(initialShop)
  const [q, setQ] = useState('')
  const [largeOnly, setLargeOnly] = useState(false)
  const [mooncakeOnly, setMooncakeOnly] = useState(false)
  const [needsCheckOnly, setNeedsCheckOnly] = useState(false)
  const [viewMode, setViewMode] = useState<'cards' | 'table'>('cards')
  const [showTotals, setShowTotals] = useState(true)
  const [sheetSyncMsg, setSheetSyncMsg] = useState('')
  const canEdit = me.user.role === 'admin' || me.user.role === 'cs'

  const shopColorMap = useMemo(
    () => Object.fromEntries(me.shops.map((s) => [s.code, s.color])),
    [me.shops],
  )

  const { data: dash } = useQuery({
    queryKey: ['dashboard', refDate],
    queryFn: () => api.getDashboard(refDate || undefined),
  })

  const { data, isLoading } = useQuery({
    queryKey: ['orders', slice, shopFilter, q, largeOnly, mooncakeOnly, needsCheckOnly, refDate],
    queryFn: () =>
      api.listOrders({
        slice,
        shop: shopFilter,
        q: q.trim(),
        largeOnly,
        mooncakeOnly,
        needsCheckOnly,
        refDate: refDate || undefined,
        limit: 250,
      }),
  })

  const checkMut = useMutation({
    mutationFn: ({ orderId, checked }: { orderId: string; checked: boolean }) =>
      api.patchOrder(orderId, { kitchen_checked: checked }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })

  const syncSheetMut = useMutation({
    mutationFn: () => api.syncWorkingFileSheet(),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      setSheetSyncMsg(res.synced > 0 ? `已同步 ${res.synced} 筆更改` : '已是最新')
      window.setTimeout(() => setSheetSyncMsg(''), 4000)
    },
    onError: () => {
      setSheetSyncMsg('同步失敗')
      window.setTimeout(() => setSheetSyncMsg(''), 4000)
    },
  })

  const handleSliceChange = (next: OrderSlice) => {
    setSlice(next)
    const nextParams = new URLSearchParams(searchParams)
    nextParams.set('slice', next)
    setSearchParams(nextParams, { replace: true })
  }

  const handleToggleKitchenCheck = (order: OrderRecord, e: React.MouseEvent) => {
    e.stopPropagation()
    checkMut.mutate({ orderId: order.shopify_order_id, checked: !order.kitchen_checked })
  }

  const groupedOrders = useMemo(() => {
    const orders = data?.orders || []
    if (slice === 'all') {
      return [{ shopLabel: '全部訂單（由最新單號起）', shopCode: 'ALL', orders }]
    }
    const groups = new Map<string, { shopLabel: string; shopCode: string; orders: OrderRecord[] }>()
    for (const o of orders) {
      const key = o.shop_label || o.shop_code || '未分配'
      if (!groups.has(key)) {
        groups.set(key, { shopLabel: key, shopCode: o.shop_code, orders: [] })
      }
      groups.get(key)!.orders.push(o)
    }
    return Array.from(groups.values())
  }, [data?.orders, slice])

  const sliceCounts: Record<OrderSlice, number | undefined> = {
    today: dash?.counts.today,
    tomorrow: dash?.counts.tomorrow,
    upcoming: dash?.counts.upcoming,
    unpaid: dash?.counts.unpaid,
    all: dash?.counts.all,
  }

  const hasActiveFilters = Boolean(shopFilter || q.trim() || largeOnly || mooncakeOnly || needsCheckOnly)

  return (
    <div className="space-y-4 pb-20 md:pb-6">
      {/* Page Title & Top Toolbar */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Shopify 訂單中心</h1>
          <p className="text-xs text-stone-500 mt-1">
            即時同步 Zapiet 取貨 / 送貨時段 · 與現有 AppSheet 保持完全一致的分類與警示規則
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
            <CalendarDays className="h-3.5 w-3.5 text-amber-600" />
            <input
              type="date"
              value={refDate || data?.reference_date || ''}
              onChange={(e) => onRefDateChange(e.target.value)}
              className="font-semibold text-stone-800 focus:outline-none tabular-nums"
            />
          </div>

          {canEdit && (
            <button
              type="button"
              onClick={() => syncSheetMut.mutate()}
              disabled={syncSheetMut.isPending}
              title="即時從 Shopify Order Summary (Working File) 拉取同事手動修改的分店 / 日期 / 生日牌"
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 shadow-[0_1px_2px_rgba(0,0,0,0.03)] hover:border-amber-300 hover:text-stone-900 disabled:opacity-60 transition-colors"
            >
              <RefreshCw className={`h-3.5 w-3.5 text-amber-600 ${syncSheetMut.isPending ? 'animate-spin' : ''}`} />
              {syncSheetMut.isPending ? '同步中…' : sheetSyncMsg || '同步 Sheet'}
            </button>
          )}

          <a
            href={`/api/orders/export/kitchen-pdf?target_date=${encodeURIComponent(
              slice === 'tomorrow'
                ? dash?.tomorrow_date || 'tomorrow'
                : refDate || data?.reference_date || 'today',
            )}`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 transition-colors"
          >
            <FileDown className="h-3.5 w-3.5" />
            列印廚房單 (PDF)
          </a>

          <div className="hidden md:inline-flex rounded-xl border border-[#E7E1D8] bg-white p-0.5 shadow-[0_1px_2px_rgba(0,0,0,0.03)]">
            <button
              type="button"
              onClick={() => setViewMode('cards')}
              className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${viewMode === 'cards'
                ? 'bg-stone-900 text-white'
                : 'text-stone-500 hover:text-stone-800'
                }`}
            >
              <LayoutGrid className="h-3.5 w-3.5" /> 卡片
            </button>
            <button
              type="button"
              onClick={() => setViewMode('table')}
              className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${viewMode === 'table'
                ? 'bg-stone-900 text-white'
                : 'text-stone-500 hover:text-stone-800'
                }`}
            >
              <List className="h-3.5 w-3.5" /> 列表
            </button>
          </div>
        </div>
      </div>

      {/* AppSheet-Matched 5 Slice Tabs */}
      <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
        {SLICE_TABS.map((tab) => {
          const active = slice === tab.key
          const count = sliceCounts[tab.key]
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => handleSliceChange(tab.key)}
              className={`inline-flex shrink-0 items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition-all ${active
                ? 'bg-stone-900 text-white shadow-sm'
                : 'bg-white border border-[#E7E1D8] text-stone-600 hover:border-amber-300 hover:text-stone-900'
                }`}
            >
              <span>{tab.label}</span>
              {count !== undefined && (
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-bold tabular-nums ${active ? 'bg-amber-400 text-stone-950' : 'bg-stone-100 text-stone-600'
                    }`}
                >
                  {count}
                </span>
              )}
            </button>
          )
        })}
      </div>

      {/* Unified Filter & Instant Search Bar */}
      <div className="flex flex-col sm:flex-row gap-2.5">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-stone-400" />
          <input
            type="text"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="即時篩選訂單號 (#12573)、產品名、SKU、生日牌、備註…"
            className="w-full rounded-xl border border-[#E7E1D8] bg-white pl-10 pr-8 py-2.5 text-sm text-stone-800 placeholder:text-stone-400 focus:border-amber-500 focus:ring-2 focus:ring-amber-500/15 focus:outline-none transition-all"
          />
          {q && (
            <button
              type="button"
              onClick={() => setQ('')}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <select
            value={shopFilter}
            onChange={(e) => setShopFilter(e.target.value)}
            className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-2.5 text-xs font-semibold text-stone-700 focus:border-amber-500 focus:outline-none"
          >
            <option value="">全部分店 / 送貨</option>
            {me.shops.map((s) => (
              <option key={s.code} value={s.code}>
                {s.label}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setLargeOnly((v) => !v)}
            className={`inline-flex items-center gap-1 rounded-xl border px-3 py-2.5 text-xs font-semibold transition-colors ${largeOnly
              ? 'border-orange-300 bg-orange-100 text-orange-800'
              : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-stone-50'
              }`}
          >
            <Flame className="h-3.5 w-3.5" /> 大單
          </button>

          <button
            type="button"
            onClick={() => setMooncakeOnly((v) => !v)}
            className={`inline-flex items-center gap-1 rounded-xl border px-3 py-2.5 text-xs font-semibold transition-colors ${mooncakeOnly
              ? 'border-amber-300 bg-amber-100 text-amber-900'
              : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-stone-50'
              }`}
          >
            <Moon className="h-3.5 w-3.5" /> 月餅
          </button>

          <button
            type="button"
            onClick={() => setNeedsCheckOnly((v) => !v)}
            className={`inline-flex items-center gap-1 rounded-xl border px-3 py-2.5 text-xs font-semibold transition-colors ${
              needsCheckOnly
                ? 'border-rose-300 bg-rose-100 text-rose-800'
                : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-stone-50'
            }`}
          >
            <AlertCircle className="h-3.5 w-3.5 text-rose-500" />
            待核對
            {(dash?.counts.needs_check ?? 0) > 0 && (
              <span className="rounded-full bg-rose-600 px-1.5 py-0.2 text-[10px] font-bold text-white tabular-nums">
                {dash?.counts.needs_check}
              </span>
            )}
          </button>

          {hasActiveFilters && (
            <button
              type="button"
              onClick={() => {
                setShopFilter('')
                setQ('')
                setLargeOnly(false)
                setMooncakeOnly(false)
                setNeedsCheckOnly(false)
              }}
              className="inline-flex items-center gap-1 rounded-xl px-2.5 py-2 text-xs font-semibold text-stone-500 hover:text-stone-900"
            >
              <X className="h-3.5 w-3.5" /> 清除
            </button>
          )}
        </div>
      </div>

      {/* Interactive Daily SKU Production Totals (Click any pill to filter!) */}
      {data && data.sku_totals.length > 0 && (
        <div className="rounded-2xl border border-amber-200/80 bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          <button
            type="button"
            onClick={() => setShowTotals((v) => !v)}
            className="w-full flex items-center justify-between px-4 py-2.5 bg-gradient-to-r from-amber-50/90 to-orange-50/40 text-xs font-bold text-amber-950"
          >
            <span>
              廚房生產總數彙總（{data.total} 張單 · {data.sku_totals.length} 款產品 · 點擊品項可即時篩選）
            </span>
            {showTotals ? <ChevronUp className="h-4 w-4 text-amber-700" /> : <ChevronDown className="h-4 w-4 text-amber-700" />}
          </button>
          {showTotals && (
            <div className="p-3 flex flex-wrap gap-2">
              {data.sku_totals.slice(0, 22).map((item) => {
                const isSelected = q.trim().toUpperCase() === item.sku && Boolean(item.sku)
                return (
                  <button
                    key={`${item.sku}-${item.title_zh}`}
                    type="button"
                    onClick={() => setQ(isSelected ? '' : item.sku || item.title_zh)}
                    className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs transition-all ${isSelected
                      ? 'border-amber-600 bg-amber-700 text-white shadow-xs'
                      : 'border-[#E7E1D8] bg-[#FAF8F5] text-stone-800 hover:border-amber-400 hover:bg-amber-50/70'
                      }`}
                  >
                    <span className="font-medium">{item.title_zh || item.title_en}</span>
                    <span
                      className={`rounded-md px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${isSelected ? 'bg-amber-900/50 text-amber-100' : 'bg-amber-700 text-white'
                        }`}
                    >
                      {item.total_qty}
                    </span>
                  </button>
                )
              })}
            </div>
          )}
        </div>
      )}

      {/* Main Order List */}
      {isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {[1, 2, 3, 4, 5, 6].map((n) => (
            <div key={n} className="h-48 rounded-2xl bg-stone-200/50 animate-pulse" />
          ))}
        </div>
      ) : !data?.orders.length ? (
        <div className="rounded-2xl border border-dashed border-stone-300 bg-white/80 py-16 text-center">
          <p className="text-sm font-semibold text-stone-600">此篩選條件下暫無訂單</p>
          {dash?.latest_order_date && slice !== 'all' && !hasActiveFilters && (
            <button
              type="button"
              onClick={() => onRefDateChange(dash.latest_order_date)}
              className="mt-3 inline-flex items-center rounded-xl bg-amber-100 px-3.5 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-200 transition-colors"
            >
              跳至最近有訂單的日期 ({dash.latest_order_date})
            </button>
          )}
        </div>
      ) : viewMode === 'cards' ? (
        <div className="space-y-6">
          {groupedOrders.map((group) => (
            <section key={group.shopLabel} className="space-y-3">
              <div className="sticky top-0 z-10 flex items-center gap-2.5 bg-[#F7F4EF]/95 py-2 backdrop-blur-sm">
                <span
                  className={`h-2.5 w-2.5 rounded-full ${shopDotColor(
                    shopColorMap[group.shopCode] || 'stone',
                  )}`}
                />
                <h2 className="text-sm font-bold text-stone-800">{group.shopLabel}</h2>
                <span className="rounded-full bg-white border border-[#E7E1D8] px-2.5 py-0.5 text-xs font-bold text-stone-700 tabular-nums">
                  {group.orders.length} 張
                </span>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {group.orders.map((order) => (
                  <OrderCard
                    key={order.shopify_order_id}
                    order={order}
                    shopColor={shopColorMap[order.shop_code] || 'stone'}
                    onSelect={onSelectOrder}
                    onToggleKitchenCheck={handleToggleKitchenCheck}
                  />
                ))}
              </div>
            </section>
          ))}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-[#E7E1D8] bg-white shadow-[0_1px_3px_rgba(28,25,23,0.04)]">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-[#E7E1D8] bg-[#FAF8F5] text-xs font-bold text-stone-500">
              <tr>
                <th className="px-4 py-3">訂單編號</th>
                <th className="px-3 py-3">取貨 / 送貨日</th>
                <th className="px-3 py-3">店鋪 / 方式</th>
                <th className="px-3 py-3">訂購項目</th>
                <th className="px-3 py-3">生日牌 / 備註</th>
                <th className="px-3 py-3">付款</th>
                <th className="px-4 py-3 text-right">備貨</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-100">
              {data.orders.map((order) => {
                const color = shopColorMap[order.shop_code] || 'stone'
                const isFulfilled = order.fulfillment_status.toLowerCase() === 'fulfilled'
                return (
                  <tr
                    key={order.shopify_order_id}
                    onClick={() => onSelectOrder(order)}
                    className="hover:bg-amber-50/50 cursor-pointer transition-colors"
                  >
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <span
                        className={`font-bold tabular-nums ${order.has_mooncake_and_cake
                          ? 'text-rose-600 underline'
                          : order.has_mooncake
                            ? 'text-amber-700 underline'
                            : 'text-stone-900'
                          } ${isFulfilled ? 'line-through text-stone-400' : ''}`}
                      >
                        {order.order_name}
                      </span>
                      {order.is_large_order && (
                        <span className="ml-1.5 rounded-full bg-orange-100 px-2 py-0.5 text-[10px] font-bold text-orange-800">
                          大單
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-3.5 whitespace-nowrap text-xs font-medium text-stone-700 tabular-nums">
                      <div>{order.pickup_date}</div>
                      {order.time_slot && <div className="text-stone-400">{order.time_slot}</div>}
                    </td>
                    <td className="px-3 py-3.5 whitespace-nowrap">
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${shopBadgeClasses(
                          color,
                        )}`}
                      >
                        {order.shop_label}
                      </span>
                    </td>
                    <td className="px-3 py-3.5 max-w-xs">
                      <div className="text-xs text-stone-700 whitespace-pre-line line-clamp-3 leading-relaxed">
                        {order.display_items}
                      </div>
                    </td>
                    <td className="px-3 py-3.5 max-w-xs text-xs">
                      {order.birthday_plate && (
                        <div className="font-semibold text-amber-900 bg-amber-50 border border-amber-200/70 rounded-lg px-2 py-0.5 mb-1">
                          🎂 {order.birthday_plate}
                        </div>
                      )}
                      {order.customer_note && (
                        <div className="text-stone-500 line-clamp-2">{order.customer_note}</div>
                      )}
                    </td>
                    <td className="px-3 py-3.5 whitespace-nowrap text-xs">
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${order.payment_status === 'PAID'
                          ? 'bg-emerald-100 text-emerald-800'
                          : 'bg-rose-100 text-rose-700'
                          }`}
                      >
                        {order.payment_status}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 text-right whitespace-nowrap">
                      <button
                        type="button"
                        onClick={(e) => handleToggleKitchenCheck(order, e)}
                        className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold transition-colors ${order.kitchen_checked
                          ? 'bg-emerald-600 text-white'
                          : 'border border-stone-200 bg-[#FAF8F5] text-stone-500 hover:border-emerald-400 hover:text-emerald-700'
                          }`}
                      >
                        <Check className="h-3.5 w-3.5" />
                        {order.kitchen_checked ? '已備貨' : '備貨'}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Mobile AppSheet-Style Fixed Bottom Tab Bar */}
      <nav className="fixed bottom-0 left-0 right-0 z-30 flex md:hidden items-center justify-around border-t border-[#E7E1D8] bg-white/95 backdrop-blur-md px-1 py-1.5 shadow-[0_-4px_16px_rgba(28,25,23,0.06)]">
        {SLICE_TABS.map((tab) => {
          const active = slice === tab.key
          const count = sliceCounts[tab.key]
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => handleSliceChange(tab.key)}
              className={`flex flex-col items-center justify-center rounded-xl px-2.5 py-1 text-[11px] font-semibold transition-colors ${active ? 'text-amber-800 bg-amber-50' : 'text-stone-500'
                }`}
            >
              <span className="tabular-nums text-xs font-bold">{count ?? '·'}</span>
              <span>{tab.label}</span>
            </button>
          )
        })}
      </nav>
    </div>
  )
}
