import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import {
  AlertCircle,
  Cake,
  CalendarDays,
  Check,
  ChevronDown,
  ChevronUp,
  FileDown,
  Flame,
  Globe,
  LayoutGrid,
  List,
  MessageCircle,
  Moon,
  Package,
  PencilLine,
  RefreshCw,
  Search,
  ShieldCheck,
  Store,
  X,
} from 'lucide-react'
import { api, shopBadgeClasses, shopDotColor } from '../api'
import { OrderCard } from '../components/OrderCard'
import { EmptyState, PageHeader, useToast } from '../components/ui'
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

function formatPaymentBadge(status: string): { text: string; cls: string } {
  const up = (status || '').toUpperCase()
  if (up === 'PAID') return { text: '已付款', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' }
  if (up === 'PENDING') return { text: '未付款', cls: 'bg-rose-50 text-rose-700 border-rose-200' }
  if (up === 'REFUNDED') return { text: '已退款', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
  return { text: up || '—', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
}

function formatTableShopLabel(order: OrderRecord): string {
  if (order.dispatch_shop) {
    return order.dispatch_shop.endsWith('送貨')
      ? order.dispatch_shop
      : `${order.dispatch_shop}送貨`
  }
  return order.shop_label || order.shop_code || '未分配'
}

export function OrdersPage({ me, refDate, onRefDateChange, onSelectOrder }: OrdersPageProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const [searchParams, setSearchParams] = useSearchParams()

  const urlSlice = searchParams.get('slice') as OrderSlice | null
  const urlShop = searchParams.get('shop') || ''
  const urlNeedsCheck = searchParams.get('needs_check') === '1'

  const [slice, setSlice] = useState<OrderSlice>(
    urlSlice && SLICE_TABS.some((t) => t.key === urlSlice) ? urlSlice : 'today',
  )
  const [shopFilter, setShopFilter] = useState(urlShop)
  const [channelFilter, setChannelFilter] = useState('')
  const [q, setQ] = useState('')
  const [largeOnly, setLargeOnly] = useState(false)
  const [mooncakeOnly, setMooncakeOnly] = useState(false)
  const [needsCheckOnly, setNeedsCheckOnly] = useState(urlNeedsCheck)
  const [viewMode, setViewMode] = useState<'cards' | 'table'>('cards')
  const [showTotals, setShowTotals] = useState(true)
  const canEdit = me.user.role === 'admin' || me.user.role === 'cs'

  // Sync inbound deep-link query params (e.g. clicking Dashboard KPI / Needs-Check banner / Shop row)
  useEffect(() => {
    if (urlSlice && SLICE_TABS.some((t) => t.key === urlSlice) && urlSlice !== slice) {
      setSlice(urlSlice)
    }
    if (urlShop !== shopFilter && searchParams.has('shop')) {
      setShopFilter(urlShop)
    }
    if (searchParams.has('needs_check')) {
      setNeedsCheckOnly(urlNeedsCheck)
    }
  }, [urlSlice, urlShop, urlNeedsCheck])

  const shopColorMap = useMemo(
    () => Object.fromEntries(me.shops.map((s) => [s.code, s.color])),
    [me.shops],
  )

  const { data: dash } = useQuery({
    queryKey: ['dashboard', refDate],
    queryFn: () => api.getDashboard(refDate || undefined),
  })

  const { data, isLoading } = useQuery({
    queryKey: ['orders', slice, shopFilter, channelFilter, q, largeOnly, mooncakeOnly, needsCheckOnly, refDate],
    queryFn: () =>
      api.listOrders({
        slice,
        shop: shopFilter,
        channel: channelFilter,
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
    onError: (err) => {
      toast.error(`更新備貨狀態失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const syncSheetMut = useMutation({
    mutationFn: () => api.syncWorkingFileSheet(),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      toast.success(
        res.synced > 0
          ? `已從 Working File 同步 ${res.synced} 筆手動更改`
          : '試算表資料已是最新，無需更新',
      )
    },
    onError: (err) => {
      toast.error(`同步 Sheet 失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const updateUrlParam = (key: string, value: string | null) => {
    const nextParams = new URLSearchParams(searchParams)
    if (value) {
      nextParams.set(key, value)
    } else {
      nextParams.delete(key)
    }
    setSearchParams(nextParams, { replace: true })
  }

  const handleSliceChange = (next: OrderSlice) => {
    setSlice(next)
    updateUrlParam('slice', next)
  }

  const handleShopChange = (nextShop: string) => {
    setShopFilter(nextShop)
    updateUrlParam('shop', nextShop || null)
  }

  const handleToggleNeedsCheck = () => {
    setNeedsCheckOnly((prev) => {
      const next = !prev
      updateUrlParam('needs_check', next ? '1' : null)
      return next
    })
  }

  const handleClearFilters = () => {
    setShopFilter('')
    setChannelFilter('')
    setQ('')
    setLargeOnly(false)
    setMooncakeOnly(false)
    setNeedsCheckOnly(false)
    const nextParams = new URLSearchParams(searchParams)
    nextParams.delete('shop')
    nextParams.delete('needs_check')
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

  const hasActiveFilters = Boolean(
    shopFilter || channelFilter || q.trim() || largeOnly || mooncakeOnly || needsCheckOnly,
  )

  return (
    <div className="space-y-4 pb-24 md:pb-6">
      {/* Compact Editorial Page Header */}
      <PageHeader
        title="Shopify 訂單中心"
        subtitle="即時同步取貨與送貨時段，與 AppSheet 保持一致分類與警示規則"
        actions={
          <>
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs shadow-2xs">
              <CalendarDays className="h-3.5 w-3.5 text-amber-700 shrink-0" />
              <input
                type="date"
                value={refDate || data?.reference_date || ''}
                onChange={(e) => onRefDateChange(e.target.value)}
                className="font-semibold text-stone-800 focus:outline-none tabular-nums bg-transparent"
              />
            </div>

            {canEdit && (
              <button
                type="button"
                onClick={() => syncSheetMut.mutate()}
                disabled={syncSheetMut.isPending}
                title="即時從 Working File 試算表拉取手動修改的分店、日期與生日牌"
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 shadow-2xs hover:border-amber-300 hover:bg-[#FAF8F5] disabled:opacity-60 transition-colors"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 text-amber-700 ${syncSheetMut.isPending ? 'animate-spin' : ''}`}
                />
                {syncSheetMut.isPending ? '同步中…' : '同步 Sheet'}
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

            <div className="hidden md:inline-flex rounded-xl border border-[#E7E1D8] bg-white p-0.5 shadow-2xs">
              <button
                type="button"
                onClick={() => setViewMode('cards')}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  viewMode === 'cards'
                    ? 'bg-[#F2EADF] text-stone-900'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                <LayoutGrid className="h-3.5 w-3.5" /> 卡片
              </button>
              <button
                type="button"
                onClick={() => setViewMode('table')}
                className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  viewMode === 'table'
                    ? 'bg-[#F2EADF] text-stone-900'
                    : 'text-stone-500 hover:text-stone-800'
                }`}
              >
                <List className="h-3.5 w-3.5" /> 列表
              </button>
            </div>
          </>
        }
      />

      {/* Unified Slice Tabs & Filter Bar */}
      <div className="rounded-2xl border border-[#E7E1D8] bg-white p-3 space-y-2.5 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
        {/* AppSheet-Matched 5 Slice Tabs */}
        <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
          {SLICE_TABS.map((tab) => {
            const active = slice === tab.key
            const count = sliceCounts[tab.key]
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => handleSliceChange(tab.key)}
                className={`inline-flex shrink-0 items-center gap-2 rounded-xl px-3.5 py-1.5 text-xs sm:text-[13px] font-semibold transition-all ${
                  active
                    ? 'bg-stone-900 text-white shadow-2xs'
                    : 'bg-[#FAF8F5] text-stone-600 hover:bg-[#F2EADF] hover:text-stone-900'
                }`}
              >
                <span>{tab.label}</span>
                {count !== undefined && (
                  <span
                    className={`rounded-full px-1.5 py-0.2 text-[11px] font-bold tabular-nums ${
                      active ? 'bg-amber-500 text-stone-950' : 'bg-white text-stone-600'
                    }`}
                  >
                    {count}
                  </span>
                )}
              </button>
            )
          })}
        </div>

        {/* Search + Filter Pills */}
        <div className="flex flex-col sm:flex-row gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-stone-400" />
            <input
              type="text"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="篩選訂單號 (#12573)、產品、SKU、生日牌、備註…"
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] pl-9 pr-8 py-2 text-xs sm:text-[13px] text-stone-800 placeholder:text-stone-400 focus:border-amber-500 focus:bg-white focus:outline-none transition-colors"
            />
            {q && (
              <button
                type="button"
                onClick={() => setQ('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
                aria-label="清除搜尋"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <select
              value={shopFilter}
              onChange={(e) => handleShopChange(e.target.value)}
              className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs font-semibold text-stone-700 focus:border-amber-500 focus:bg-white focus:outline-none"
            >
              <option value="">全部分店 / 送貨</option>
              {me.shops.map((s) => (
                <option key={s.code} value={s.code}>
                  {s.label}
                </option>
              ))}
            </select>

            <select
              value={channelFilter}
              onChange={(e) => setChannelFilter(e.target.value)}
              className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs font-semibold text-stone-700 focus:border-amber-500 focus:bg-white focus:outline-none"
            >
              <option value="">全部來源</option>
              <option value="online_store">網店</option>
              <option value="draft_order">草稿單</option>
              <option value="pos">門市 POS</option>
            </select>

            <button
              type="button"
              onClick={() => setLargeOnly((v) => !v)}
              className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-2 text-xs font-semibold transition-colors ${
                largeOnly
                  ? 'border-orange-300 bg-orange-50 text-orange-800'
                  : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
              }`}
            >
              <Flame className="h-3.5 w-3.5 text-orange-500" /> 大單
            </button>

            <button
              type="button"
              onClick={() => setMooncakeOnly((v) => !v)}
              className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-2 text-xs font-semibold transition-colors ${
                mooncakeOnly
                  ? 'border-amber-300 bg-amber-50 text-amber-900'
                  : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
              }`}
            >
              <Moon className="h-3.5 w-3.5 text-amber-600" /> 月餅
            </button>

            <button
              type="button"
              onClick={handleToggleNeedsCheck}
              className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-2 text-xs font-semibold transition-colors ${
                needsCheckOnly
                  ? 'border-rose-300 bg-rose-50 text-rose-800'
                  : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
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
                onClick={handleClearFilters}
                className="inline-flex items-center gap-1 rounded-xl px-2 py-2 text-xs font-semibold text-stone-500 hover:text-stone-900"
              >
                <X className="h-3.5 w-3.5" /> 重設
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Collapsible Daily SKU Production Totals */}
      {data && data.sku_totals.length > 0 && (
        <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          <button
            type="button"
            onClick={() => setShowTotals((v) => !v)}
            className="w-full flex items-center justify-between px-4 py-2.5 bg-[#FAF8F5] text-xs font-bold text-stone-800 hover:bg-[#F5F0E8] transition-colors"
          >
            <span className="tabular-nums">
              廚房生產總數彙總（{data.total} 張單 · {data.sku_totals.length} 款產品 · 點擊品項快速篩選）
            </span>
            {showTotals ? (
              <ChevronUp className="h-4 w-4 text-stone-500" />
            ) : (
              <ChevronDown className="h-4 w-4 text-stone-500" />
            )}
          </button>
          {showTotals && (
            <div className="p-3 flex flex-wrap gap-1.5 border-t border-[#E7E1D8]/70">
              {data.sku_totals.slice(0, 24).map((item) => {
                const isSelected = q.trim().toUpperCase() === item.sku && Boolean(item.sku)
                return (
                  <button
                    key={`${item.sku}-${item.title_zh}`}
                    type="button"
                    onClick={() => setQ(isSelected ? '' : item.sku || item.title_zh)}
                    className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1 text-xs transition-all ${
                      isSelected
                        ? 'border-amber-700 bg-amber-700 text-white shadow-2xs'
                        : 'border-[#E7E1D8] bg-[#FAF8F5] text-stone-800 hover:border-amber-400 hover:bg-amber-50/60'
                    }`}
                  >
                    <span className="font-medium">{item.title_zh || item.title_en}</span>
                    <span
                      className={`rounded-md px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${
                        isSelected ? 'bg-amber-900/50 text-amber-100' : 'bg-white border border-[#E7E1D8] text-amber-900'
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
            <div key={n} className="h-48 rounded-2xl border border-[#E7E1D8] bg-white/70 animate-pulse" />
          ))}
        </div>
      ) : !data?.orders.length ? (
        <EmptyState
          icon={<Package className="h-5 w-5" />}
          title="此篩選條件下暫無訂單"
          description={hasActiveFilters ? '可清除上方篩選條件或切換其他日期查看。' : undefined}
          action={
            hasActiveFilters ? (
              <button
                type="button"
                onClick={handleClearFilters}
                className="rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
              >
                清除所有篩選
              </button>
            ) : dash?.latest_order_date && slice !== 'all' ? (
              <button
                type="button"
                onClick={() => onRefDateChange(dash.latest_order_date)}
                className="inline-flex items-center rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-800 transition-colors"
              >
                跳至最近有訂單的日期（{dash.latest_order_date}）
              </button>
            ) : undefined
          }
        />
      ) : viewMode === 'cards' ? (
        <div className="space-y-6">
          {groupedOrders.map((group) => (
            <section key={group.shopLabel} className="space-y-3">
              {/* Fixed mobile sticky offset clears the 56px top navbar cleanly */}
              <div className="sticky top-14 md:top-0 z-10 flex items-center gap-2.5 bg-[#FAF8F5]/95 py-2 backdrop-blur-sm">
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
        <div className="overflow-x-auto rounded-2xl border border-[#E7E1D8] bg-white shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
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
            <tbody className="divide-y divide-[#E7E1D8]/70">
              {data.orders.map((order) => {
                const color = shopColorMap[order.shop_code] || 'stone'
                const isFulfilled = order.fulfillment_status.toLowerCase() === 'fulfilled'
                const pay = formatPaymentBadge(order.payment_status)
                return (
                  <tr
                    key={order.shopify_order_id}
                    onClick={() => onSelectOrder(order)}
                    className="hover:bg-[#FAF8F5] cursor-pointer transition-colors"
                  >
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span
                          className={`font-bold tabular-nums ${
                            order.has_mooncake_and_cake
                              ? 'text-rose-600 underline'
                              : order.has_mooncake
                                ? 'text-amber-800 underline'
                                : 'text-stone-900'
                          } ${isFulfilled ? 'line-through text-stone-400' : ''}`}
                        >
                          {order.order_name}
                        </span>
                        {order.is_large_order && (
                          <span className="rounded-full bg-orange-100 px-1.5 py-0.5 text-[10px] font-bold text-orange-800">
                            大單
                          </span>
                        )}
                        {order.has_manual_override && (
                          <span
                            title="CS 已人工修正並鎖定"
                            className="inline-flex items-center gap-0.5 rounded-full bg-sky-50 border border-sky-200 px-1.5 py-0.5 text-[10px] font-bold text-sky-700"
                          >
                            <ShieldCheck className="h-2.5 w-2.5" /> 已修正
                          </span>
                        )}
                        {order.has_inbox_contact && (
                          <span
                            title={`客人曾透過 ${(order.inbox_channels || []).join(' / ') || '訊息'} 聯絡我們，請點開查看是否有額外要求`}
                            className="inline-flex items-center gap-0.5 rounded-full bg-emerald-50 border border-emerald-200 px-1.5 py-0.5 text-[10px] font-bold text-emerald-700"
                          >
                            <MessageCircle className="h-2.5 w-2.5" /> 曾聯絡
                          </span>
                        )}
                        {order.order_channel === 'online_store' && (
                          <span
                            title="來源渠道：網店 (Online Store)"
                            className="inline-flex items-center gap-0.5 rounded-full bg-stone-100 border border-stone-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-stone-600"
                          >
                            <Globe className="h-2.5 w-2.5" /> 網店
                          </span>
                        )}
                        {order.order_channel === 'draft_order' && (
                          <span
                            title={
                              order.created_by_staff
                                ? `來源渠道：草稿單（建立員工：${order.created_by_staff}）`
                                : '來源渠道：草稿單 (Shopify Draft Order)'
                            }
                            className="inline-flex items-center gap-0.5 rounded-full bg-violet-50 border border-violet-200 px-1.5 py-0.5 text-[10px] font-bold text-violet-700"
                          >
                            <PencilLine className="h-2.5 w-2.5 shrink-0" />
                            <span>
                              {order.created_by_staff ? `草稿單 · ${order.created_by_staff}` : '草稿單'}
                            </span>
                          </span>
                        )}
                        {order.order_channel === 'pos' && (
                          <span
                            title={
                              order.created_by_staff
                                ? `來源渠道：門市 POS（建立員工：${order.created_by_staff}）`
                                : '來源渠道：門市 POS'
                            }
                            className="inline-flex items-center gap-0.5 rounded-full bg-teal-50 border border-teal-200 px-1.5 py-0.5 text-[10px] font-bold text-teal-700"
                          >
                            <Store className="h-2.5 w-2.5 shrink-0" />
                            <span>
                              {order.created_by_staff ? `POS · ${order.created_by_staff}` : '門市 POS'}
                            </span>
                          </span>
                        )}
                      </div>
                      {order.needs_check_reasons && (
                        <div className="mt-1 inline-flex items-center gap-1 text-[11px] font-semibold text-rose-600 max-w-[190px] truncate" title={order.needs_check_reasons}>
                          <AlertCircle className="h-3 w-3 shrink-0" />
                          <span className="truncate">{order.needs_check_reasons}</span>
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-3.5 whitespace-nowrap text-xs font-medium text-stone-700 tabular-nums">
                      <div>{order.pickup_date || '未指定'}</div>
                      {order.time_slot && <div className="text-stone-400">{order.time_slot}</div>}
                    </td>
                    <td className="px-3 py-3.5 whitespace-nowrap">
                      <span
                        className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${shopBadgeClasses(
                          color,
                        )}`}
                      >
                        {formatTableShopLabel(order)}
                      </span>
                    </td>
                    <td className="px-3 py-3.5 max-w-xs">
                      <div className="text-xs text-stone-700 whitespace-pre-line line-clamp-3 leading-relaxed">
                        {order.display_items}
                      </div>
                    </td>
                    <td className="px-3 py-3.5 max-w-xs text-xs space-y-1">
                      {order.birthday_plate && (
                        <div className="inline-flex items-center gap-1 font-semibold text-amber-900 bg-amber-50 border border-amber-200/80 rounded-lg px-2 py-0.5 max-w-full">
                          <Cake className="h-3 w-3 shrink-0 text-amber-700" />
                          <span className="truncate">{order.birthday_plate}</span>
                        </div>
                      )}
                      {order.customer_note && (
                        <div className="text-stone-500 line-clamp-2">{order.customer_note}</div>
                      )}
                    </td>
                    <td className="px-3 py-3.5 whitespace-nowrap text-xs">
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${pay.cls}`}
                      >
                        {pay.text}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 text-right whitespace-nowrap">
                      <button
                        type="button"
                        onClick={(e) => handleToggleKitchenCheck(order, e)}
                        className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold transition-colors ${
                          order.kitchen_checked
                            ? 'bg-emerald-600 text-white hover:bg-emerald-700'
                            : 'border border-[#E7E1D8] bg-[#FAF8F5] text-stone-600 hover:border-emerald-400 hover:text-emerald-700'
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

      {/* Mobile Fixed Bottom Slice Tab Bar with Safe Area Padding */}
      <nav className="fixed bottom-0 left-0 right-0 z-30 flex md:hidden items-center justify-around border-t border-[#E7E1D8] bg-white/95 backdrop-blur-md px-1 pt-1.5 pb-safe shadow-[0_-4px_16px_rgba(28,25,23,0.06)]">
        {SLICE_TABS.map((tab) => {
          const active = slice === tab.key
          const count = sliceCounts[tab.key]
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => handleSliceChange(tab.key)}
              className={`flex flex-col items-center justify-center rounded-xl px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                active ? 'text-amber-800 bg-[#F2EADF]' : 'text-stone-500'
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
