import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  Cake,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  Clock,
  CreditCard,
  FileDown,
  FileSpreadsheet,
  Flame,
  Inbox,
  Package,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
} from 'lucide-react'
import { api, shopDotColor } from '../api'
import { OpsWatchdogCard } from '../components/OpsWatchdogCard'
import { EmptyState, PageHeader } from '../components/ui'
import type { MeResponse, OrderRecord } from '../types'

interface DashboardProps {
  me: MeResponse
  refDate: string
  onRefDateChange: (d: string) => void
  onSelectOrder: (order: OrderRecord) => void
}

const WEEKDAYS_ZH = ['日', '一', '二', '三', '四', '五', '六']

function formatWeekdayZh(isoDate: string): string {
  if (!isoDate) return ''
  const d = new Date(`${isoDate}T00:00:00`)
  if (Number.isNaN(d.getTime())) return ''
  return `星期${WEEKDAYS_ZH[d.getDay()]}`
}

function getHkDateStr(): string {
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Hong_Kong',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(new Date())
    const y = parts.find((p) => p.type === 'year')?.value
    const m = parts.find((p) => p.type === 'month')?.value
    const d = parts.find((p) => p.type === 'day')?.value
    if (y && m && d) return `${y}-${m}-${d}`
  } catch {
    // Fallback below
  }
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

function getHkGreetingZh(): string {
  let hr = new Date().getHours()
  try {
    const raw = new Intl.DateTimeFormat('en-US', {
      timeZone: 'Asia/Hong_Kong',
      hour: 'numeric',
      hour12: false,
    }).format(new Date())
    const parsed = Number.parseInt(raw, 10)
    if (!Number.isNaN(parsed)) {
      hr = parsed % 24
    }
  } catch {
    // Fallback below
  }
  if (hr >= 5 && hr < 12) return '早安'
  if (hr >= 12 && hr < 18) return '午安'
  if (hr >= 18 && hr < 23) return '晚上好'
  return '夜深了'
}

export function Dashboard({ me, refDate, onRefDateChange, onSelectOrder }: DashboardProps) {
  const hkToday = getHkDateStr()
  const isCustomRefDate = Boolean(refDate && refDate !== hkToday)

  const { data, isLoading, refetch, isFetching } = useQuery({
    queryKey: ['dashboard', refDate],
    queryFn: () => api.getDashboard(refDate || undefined),
  })

  const { data: todayOrders } = useQuery({
    queryKey: ['orders', 'today', 'dashboard-plates', refDate],
    queryFn: () => api.listOrders({ slice: 'today', refDate: refDate || undefined, limit: 100 }),
  })

  const { data: upcomingLarge } = useQuery({
    queryKey: ['orders', 'upcoming', 'dashboard-large', refDate],
    queryFn: () =>
      api.listOrders({ slice: 'upcoming', largeOnly: true, refDate: refDate || undefined, limit: 8 }),
  })

  // Reuses sidebar query key cache (zero duplicate network calls)
  const { data: inboxSummary } = useQuery({
    queryKey: ['inbox-threads', 'sidebar-count'],
    queryFn: () => api.listInboxThreads({ status: 'open' }),
    staleTime: 30_000,
  })

  const next7Days = data?.next_7_days || []
  const maxOrders = Math.max(1, ...next7Days.map((d) => d.orders))
  const weekOrdersTotal = next7Days.reduce((acc, d) => acc + d.orders, 0)
  const weekUnitsTotal = next7Days.reduce((acc, d) => acc + d.units, 0)

  const shopColorMap = Object.fromEntries(me.shops.map((s) => [s.code, s.color]))
  const todayPlates = (todayOrders?.orders || []).filter((o) => Boolean(o.birthday_plate))
  const upcomingShops = data?.upcoming_by_shop || []
  const maxShopOrders = Math.max(1, ...upcomingShops.map((s) => s.order_count))

  const todayCount = data?.counts.today ?? 0
  const todayChecked = data?.counts.today_checked ?? 0
  const uncheckedToday = Math.max(0, todayCount - todayChecked)
  const todayCheckedPct = todayCount > 0 ? Math.round((todayChecked / todayCount) * 100) : 100
  const needsCheckCount = data?.counts.needs_check ?? 0
  const unpaidCount = data?.counts.unpaid ?? 0

  const inboxOpenCount = inboxSummary?.counts.open ?? 0
  const inboxProofCount = inboxSummary?.counts.payment_proof ?? 0

  const m18Uploaded = data?.m18_today?.uploaded ?? 0
  const m18Total = data?.m18_today?.total ?? 15
  const m18Pct = m18Total > 0 ? Math.min(100, Math.round((m18Uploaded / m18Total) * 100)) : 0

  // Compact system health tally
  const coreIntegrations = [
    me.integrations.shopify_webhook,
    me.integrations.shopify_admin,
    me.integrations.appsheet_sheet_mirror,
    Boolean(me.integrations.production_qty_sheet),
    Boolean(me.integrations.shipping_drive),
  ]
  const connectedCount = coreIntegrations.filter(Boolean).length
  const allCoreConnected = connectedCount === coreIntegrations.length

  // Status-driven, non-repetitive editorial subtitle
  const statusSubtitle = (() => {
    const alerts: string[] = []
    if (needsCheckCount > 0) alerts.push(`${needsCheckCount} 張訂單待核對`)
    if (inboxProofCount > 0) alerts.push(`${inboxProofCount} 份入數證明待確認`)
    if (alerts.length > 0) {
      return `目前有 ${alerts.join('、')}，建議優先處理。`
    }
    if (uncheckedToday > 0) {
      return `今日備貨完成度 ${todayCheckedPct}%（尚餘 ${uncheckedToday} 張待備貨），整體運作順暢。`
    }
    if (todayCount > 0) {
      return '今日已付款訂單已全部完成備貨，營運狀態良好。'
    }
    return '今日暫無待取貨或送貨訂單，可檢視明日預備及客服收件箱。'
  })()

  return (
    <div className="space-y-5">
      {/* Compact Editorial Greeting Header */}
      <PageHeader
        eyebrow={
          <span className="inline-flex items-center gap-1.5 rounded-full bg-[#F2EADF] px-2.5 py-0.5 text-[11px] font-semibold text-amber-900 tabular-nums">
            <span>{data?.reference_date || hkToday}</span>
            <span className="text-amber-700/50">·</span>
            <span>{formatWeekdayZh(data?.reference_date || hkToday)}</span>
            {isCustomRefDate && (
              <span className="ml-1 rounded-full bg-amber-700 px-1.5 py-0.2 text-[10px] font-bold text-white">
                非今日視圖
              </span>
            )}
          </span>
        }
        title={`${getHkGreetingZh()}，${me.user.name}`}
        subtitle={statusSubtitle}
        actions={
          <>
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs shadow-2xs">
              <CalendarDays className="h-3.5 w-3.5 text-amber-700 shrink-0" />
              <span className="text-stone-400">基準日</span>
              <input
                type="date"
                value={refDate || data?.reference_date || hkToday}
                onChange={(e) => onRefDateChange(e.target.value)}
                className="font-semibold text-stone-800 focus:outline-none tabular-nums bg-transparent"
              />
            </div>

            {isCustomRefDate && (
              <button
                type="button"
                onClick={() => onRefDateChange('')}
                className="inline-flex items-center gap-1 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100 transition-colors"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                回到今天
              </button>
            )}

            <button
              type="button"
              onClick={() => refetch()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isFetching ? 'animate-spin text-amber-700' : 'text-stone-500'}`}
              />
              更新
            </button>

            <a
              href={`/api/orders/export/kitchen-pdf?target_date=${encodeURIComponent(
                refDate || data?.reference_date || 'today',
              )}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 transition-colors"
            >
              <FileDown className="h-3.5 w-3.5" />
              列印廚房單 (PDF)
            </a>
          </>
        }
      />

      {/* Conditional Action Strip: Needs CS Check */}
      {needsCheckCount > 0 && (
        <Link
          to="/orders?slice=upcoming&needs_check=1"
          className="group flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-2xl border border-rose-200 bg-rose-50/70 px-4 py-3 text-xs transition-colors hover:border-rose-300 hover:bg-rose-50"
        >
          <div className="flex items-center gap-2.5 text-rose-900">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-xl bg-rose-100 text-rose-600">
              <AlertCircle className="h-4 w-4" />
            </span>
            <div>
              <span className="font-bold tabular-nums">有 {needsCheckCount} 張訂單待 CS 核對</span>
              <span className="ml-1.5 text-rose-800/80">
                缺少日期、漏填生日牌、未分派送貨店或與 Shopify 更改不同
              </span>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 font-bold text-rose-700 shrink-0 group-hover:translate-x-0.5 transition-transform">
            立即處理 <ArrowRight className="h-3.5 w-3.5" />
          </span>
        </Link>
      )}

      {/* 4 KPI Cards — Focal Hero Today Card + 3 Calm Supporting Cards (3-Color Discipline) */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
        {/* Card 1: Signature Editorial Hero — Today */}
        <Link
          to="/orders?slice=today"
          className="group relative overflow-hidden rounded-2xl border border-amber-200/90 bg-gradient-to-br from-white via-white to-[#F5EFE6] p-4 sm:p-5 shadow-[0_2px_8px_rgba(180,83,9,0.05)] transition-all hover:-translate-y-0.5 hover:border-amber-300 hover:shadow-md"
        >
          <div className="flex items-center justify-between text-xs font-semibold text-amber-900/80">
            <span>今日訂單</span>
            <span className="rounded-xl bg-amber-100/80 p-1.5 text-amber-800">
              <Package className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline justify-between gap-2">
            <span className="text-3xl sm:text-[34px] font-bold tracking-tight text-stone-900 tabular-nums leading-none">
              {isLoading ? '—' : todayCount}
            </span>
            <span className="text-[11px] font-semibold text-emerald-700 tabular-nums">
              已備貨 {todayChecked}/{todayCount}
            </span>
          </div>
          <div className="mt-3.5 flex items-center gap-2">
            <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-amber-900/10">
              <div
                style={{ width: `${todayCount > 0 ? todayCheckedPct : 0}%` }}
                className="h-full rounded-full bg-emerald-600 transition-all duration-300"
              />
            </div>
            <span className="text-[11px] font-bold text-stone-500 tabular-nums">
              {todayCount > 0 ? `${todayCheckedPct}%` : '—'}
            </span>
          </div>
        </Link>

        {/* Card 2: Tomorrow Lookahead */}
        <Link
          to="/orders?slice=tomorrow"
          className="group rounded-2xl border border-[#E7E1D8] bg-white p-4 sm:p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)] transition-all hover:-translate-y-0.5 hover:border-[#D6CEC2] hover:shadow-sm"
        >
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>明日預備 ({data?.tomorrow_date?.slice(5) || ''})</span>
            <span className="rounded-xl bg-[#F5F0E8] p-1.5 text-stone-600">
              <Clock className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-bold tracking-tight text-stone-900 tabular-nums leading-none">
              {isLoading ? '—' : data?.counts.tomorrow ?? 0}
            </span>
            <span className="text-xs text-stone-400">張已付款</span>
          </div>
          <div className="mt-3.5 text-xs font-semibold text-stone-600 group-hover:text-amber-800 inline-flex items-center gap-1 transition-colors">
            檢視明日清單 <ArrowRight className="h-3 w-3 group-hover:translate-x-0.5 transition-transform" />
          </div>
        </Link>

        {/* Card 3: Unpaid Action Queue (Rose accent ONLY when > 0) */}
        <Link
          to="/orders?slice=unpaid"
          className={`group rounded-2xl border bg-white p-4 sm:p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)] transition-all hover:-translate-y-0.5 hover:shadow-sm ${
            unpaidCount > 0
              ? 'border-rose-200/90 hover:border-rose-300'
              : 'border-[#E7E1D8] hover:border-[#D6CEC2]'
          }`}
        >
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>未付款待跟進</span>
            <span
              className={`rounded-xl p-1.5 ${
                unpaidCount > 0 ? 'bg-rose-50 text-rose-600' : 'bg-[#F5F0E8] text-stone-500'
              }`}
            >
              <AlertTriangle className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span
              className={`text-3xl font-bold tracking-tight tabular-nums leading-none ${
                unpaidCount > 0 ? 'text-rose-600' : 'text-stone-900'
              }`}
            >
              {isLoading ? '—' : unpaidCount}
            </span>
            <span className="text-xs text-stone-400">待確認付款</span>
          </div>
          <div
            className={`mt-3.5 text-xs font-semibold inline-flex items-center gap-1 transition-colors ${
              unpaidCount > 0 ? 'text-rose-600' : 'text-stone-500 group-hover:text-stone-800'
            }`}
          >
            {unpaidCount > 0 ? '立即跟進付款' : '全部已結清'}
            <ArrowRight className="h-3 w-3 group-hover:translate-x-0.5 transition-transform" />
          </div>
        </Link>

        {/* Card 4: Upcoming Pipeline */}
        <Link
          to="/orders?slice=upcoming"
          className="group rounded-2xl border border-[#E7E1D8] bg-white p-4 sm:p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)] transition-all hover:-translate-y-0.5 hover:border-[#D6CEC2] hover:shadow-sm"
        >
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>未來待完成總量</span>
            <span className="rounded-xl bg-[#F5F0E8] p-1.5 text-amber-800">
              <Flame className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-bold tracking-tight text-stone-900 tabular-nums leading-none">
              {isLoading ? '—' : data?.counts.upcoming ?? 0}
            </span>
            <span className="rounded-full bg-[#F5F0E8] px-2 py-0.5 text-[11px] font-semibold text-amber-900 tabular-nums">
              大單 {data?.counts.upcoming_large ?? 0}
            </span>
          </div>
          <div className="mt-3.5 text-xs text-stone-500 tabular-nums">
            月餅＋蛋糕警示：{data?.counts.upcoming_mooncake_cake ?? 0} 張
          </div>
        </Link>
      </div>

      {/* v0.8.0 AI Ops Watchdog & Anomaly Scanner */}
      <OpsWatchdogCard userRole={me.user.role} onSelectOrder={onSelectOrder} />

      {/* Main 12-Col Bento Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* LEFT 8 COLS: Editorial 7-Day Chart + Clean Attention Lists */}
        <div className="lg:col-span-8 space-y-5">
          {/* Compact 7-Day Schedule Strip (Reclaims ~200px so Action Lists sit above the fold) */}
          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-bold text-stone-900">未來 7 日排程概覽</h2>
                <span className="rounded-full bg-[#F5F0E8] px-2.5 py-0.5 text-[11px] font-semibold text-stone-700 tabular-nums">
                  合計 {weekOrdersTotal} 單 · {weekUnitsTotal} 件
                </span>
              </div>
              <span className="text-[11px] text-stone-400 tabular-nums">
                點擊日期切換檢視 · 累積 {data?.counts.all ?? 0} 單
              </span>
            </div>

            <div className="overflow-x-auto pb-0.5">
              <div className="grid grid-cols-7 gap-2 min-w-[520px]">
                {next7Days.map((day, idx) => {
                  const hasOrders = day.orders > 0
                  const pct = hasOrders ? Math.max(16, Math.round((day.orders / maxOrders) * 100)) : 0
                  const shortDate = day.date.slice(5).replace('-', '/')
                  const dayOfWeek = new Date(`${day.date}T00:00:00`).getDay()
                  const wd = WEEKDAYS_ZH[dayOfWeek]
                  const isWeekend = dayOfWeek === 0 || dayOfWeek === 6
                  const isSelected = idx === 0

                  return (
                    <button
                      key={day.date}
                      type="button"
                      onClick={() => onRefDateChange(day.date === hkToday ? '' : day.date)}
                      title={`${day.date}（星期${wd}）：${day.orders} 張單 · 共 ${day.units} 件`}
                      className={`group text-left rounded-xl border p-2.5 transition-all flex flex-col justify-between gap-2 ${
                        isSelected
                          ? 'border-amber-400 bg-[#F5EFE6] ring-1 ring-amber-200/80 shadow-2xs'
                          : hasOrders
                            ? 'border-[#E7E1D8] bg-white hover:border-amber-300 hover:bg-[#FAF8F5]'
                            : 'border-[#E7E1D8]/80 bg-[#FAF8F5]/60 hover:border-[#D6CEC2]'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span
                          className={`text-[11px] font-semibold tabular-nums ${
                            isSelected ? 'text-amber-900' : 'text-stone-600'
                          }`}
                        >
                          {day.date === hkToday ? '今日' : shortDate}
                        </span>
                        <span
                          className={`rounded px-1 py-0.2 text-[10px] font-semibold ${
                            isWeekend
                              ? 'bg-amber-100/80 text-amber-900'
                              : 'text-stone-400'
                          }`}
                        >
                          {wd}
                        </span>
                      </div>

                      <div className="flex items-baseline justify-between gap-1">
                        <span
                          className={`text-lg font-bold tabular-nums leading-none ${
                            isSelected
                              ? 'text-amber-900'
                              : hasOrders
                                ? 'text-stone-900'
                                : 'text-stone-300'
                          }`}
                        >
                          {day.orders}
                        </span>
                        <span className="text-[10px] text-stone-400 tabular-nums">
                          {day.units > 0 ? `${day.units}件` : '—'}
                        </span>
                      </div>

                      <div className="h-1 w-full overflow-hidden rounded-full bg-[#E7E1D8]/80">
                        <div
                          style={{ width: `${pct}%` }}
                          className={`h-full rounded-full transition-all duration-200 ${
                            isSelected
                              ? 'bg-amber-700'
                              : isWeekend
                                ? 'bg-amber-500'
                                : 'bg-amber-700/55 group-hover:bg-amber-600'
                          }`}
                        />
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>
          </div>

          {/* Crisp Editorial Attention Lists: Birthday Plates & Large Orders */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Birthday Plates */}
            <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden flex flex-col shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
              <div className="px-5 py-3.5 border-b border-[#E7E1D8]/80 flex items-center justify-between">
                <h3 className="text-sm font-bold text-stone-900 flex items-center gap-1.5">
                  <Cake className="h-4 w-4 text-amber-700" />
                  當日生日牌清單
                </h3>
                <span className="text-xs font-bold text-amber-900 bg-[#F2EADF] rounded-full px-2 py-0.5 tabular-nums">
                  {todayPlates.length}
                </span>
              </div>

              {todayPlates.length ? (
                <div className="divide-y divide-[#E7E1D8]/60">
                  {todayPlates.map((o) => (
                    <button
                      key={o.shopify_order_id}
                      type="button"
                      onClick={() => onSelectOrder(o)}
                      className="group w-full text-left px-4 py-3 border-l-[3px] border-l-amber-500 hover:bg-[#FAF8F5] transition-colors flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 text-xs">
                          <span className="font-bold text-stone-900 tabular-nums">{o.order_name}</span>
                          <span className="text-stone-400 truncate">{o.shop_label}</span>
                        </div>
                        <div className="text-[13px] font-semibold text-stone-800 mt-0.5 line-clamp-2 leading-snug">
                          {o.birthday_plate}
                        </div>
                      </div>
                      <ChevronRight className="h-4 w-4 text-stone-300 group-hover:text-amber-700 shrink-0 transition-colors" />
                    </button>
                  ))}
                </div>
              ) : (
                <div className="p-4 flex-1 flex items-center justify-center">
                  <EmptyState
                    icon={<Cake className="h-4.5 w-4.5" />}
                    title="當日暫無需要製作的生日牌"
                    className="py-7 w-full border-0 bg-transparent"
                  />
                </div>
              )}
            </div>

            {/* Upcoming Large Orders */}
            <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden flex flex-col shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
              <div className="px-5 py-3.5 border-b border-[#E7E1D8]/80 flex items-center justify-between">
                <h3 className="text-sm font-bold text-stone-900 flex items-center gap-1.5">
                  <Flame className="h-4 w-4 text-amber-700" />
                  即將到來的大單提醒
                </h3>
                <span className="text-xs font-bold text-amber-900 bg-[#F2EADF] rounded-full px-2 py-0.5 tabular-nums">
                  {upcomingLarge?.total ?? 0}
                </span>
              </div>

              {upcomingLarge?.orders.length ? (
                <div className="divide-y divide-[#E7E1D8]/60">
                  {upcomingLarge.orders.slice(0, 4).map((o) => (
                    <button
                      key={o.shopify_order_id}
                      type="button"
                      onClick={() => onSelectOrder(o)}
                      className="group w-full text-left px-4 py-3 border-l-[3px] border-l-orange-500 hover:bg-[#FAF8F5] transition-colors flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 text-xs">
                          <span className="font-bold text-stone-900 tabular-nums">
                            {o.order_name} · {o.pickup_date.slice(5)}
                          </span>
                          <span className="rounded-full bg-orange-50 border border-orange-200 px-1.5 py-0.2 text-[10px] font-bold text-orange-800 tabular-nums">
                            {o.total_units} 件
                          </span>
                        </div>
                        <div className="text-xs text-stone-500 truncate mt-0.5">
                          {o.shop_label} · {o.display_items.replace(/\n/g, ' / ')}
                        </div>
                      </div>
                      <ChevronRight className="h-4 w-4 text-stone-300 group-hover:text-amber-700 shrink-0 transition-colors" />
                    </button>
                  ))}
                </div>
              ) : (
                <div className="p-4 flex-1 flex items-center justify-center">
                  <EmptyState
                    icon={<Flame className="h-4.5 w-4.5" />}
                    title="未來幾日暫無大單"
                    className="py-7 w-full border-0 bg-transparent"
                  />
                </div>
              )}
            </div>
          </div>
        </div>

        {/* RIGHT 4 COLS: AI Inbox Pulse + Visual Shop Load + Daily Routine + Compact Health Pill */}
        <div className="lg:col-span-4 space-y-5">
          {/* 1. AI Unified Inbox Pulse */}
          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-sm font-bold text-stone-900 flex items-center gap-1.5">
                <Inbox className="h-4 w-4 text-amber-700" />
                客服收件箱動態
              </h2>
              <Link
                to="/inbox"
                className="text-xs font-semibold text-amber-800 hover:underline inline-flex items-center gap-0.5"
              >
                開啟收件箱 <ArrowRight className="h-3 w-3" />
              </Link>
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <Link
                to="/inbox"
                className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/80 p-3 hover:border-amber-300 hover:bg-amber-50/40 transition-colors"
              >
                <div className="text-[11px] font-semibold text-stone-500">未回覆查詢</div>
                <div className="mt-1 flex items-baseline gap-1.5">
                  <span
                    className={`text-2xl font-bold tabular-nums ${
                      inboxOpenCount > 0 ? 'text-stone-900' : 'text-stone-400'
                    }`}
                  >
                    {inboxOpenCount}
                  </span>
                  <span className="text-[11px] text-stone-400">則</span>
                </div>
              </Link>

              <Link
                to="/inbox"
                className={`rounded-xl border p-3 transition-colors ${
                  inboxProofCount > 0
                    ? 'border-amber-200 bg-amber-50/60 hover:border-amber-300'
                    : 'border-[#E7E1D8] bg-[#FAF8F5]/80 hover:border-amber-300'
                }`}
              >
                <div className="flex items-center gap-1 text-[11px] font-semibold text-stone-500">
                  <CreditCard className="h-3 w-3 text-amber-700" />
                  待核入數證明
                </div>
                <div className="mt-1 flex items-baseline gap-1.5">
                  <span
                    className={`text-2xl font-bold tabular-nums ${
                      inboxProofCount > 0 ? 'text-amber-800' : 'text-stone-400'
                    }`}
                  >
                    {inboxProofCount}
                  </span>
                  <span className="text-[11px] text-stone-400">份</span>
                </div>
              </Link>
            </div>
          </div>

          {/* 2. Shop Distribution with Proportional Horizontal Mini-Bars */}
          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-sm font-bold text-stone-900">分店 / 送貨負荷</h2>
              <span className="text-[11px] text-stone-400">今日及之後</span>
            </div>

            {upcomingShops.length ? (
              <div className="space-y-2.5">
                {upcomingShops.map((row) => {
                  const widthPct = Math.max(8, Math.round((row.order_count / maxShopOrders) * 100))
                  return (
                    <Link
                      key={row.shop_label}
                      to={`/orders?slice=upcoming&shop=${encodeURIComponent(row.shop_code)}`}
                      className="group block rounded-xl px-2.5 py-1.5 -mx-2.5 hover:bg-[#FAF8F5] transition-colors"
                    >
                      <div className="flex items-center justify-between text-xs mb-1.5">
                        <span className="inline-flex items-center gap-2 font-medium text-stone-800">
                          <span
                            className={`h-2 w-2 rounded-full shrink-0 ${shopDotColor(
                              shopColorMap[row.shop_code] || 'stone',
                            )}`}
                          />
                          <span>{row.shop_label}</span>
                        </span>
                        <span className="font-bold text-stone-800 tabular-nums">
                          {row.order_count} 張
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#F5F0E8]">
                        <div
                          style={{ width: `${widthPct}%` }}
                          className="h-full rounded-full bg-amber-700/75 group-hover:bg-amber-700 transition-all duration-300"
                        />
                      </div>
                    </Link>
                  )
                })}
              </div>
            ) : (
              <p className="text-xs text-stone-400 py-5 text-center">暫無即將到來訂單</p>
            )}
          </div>

          {/* 3. Unified Daily Operations Routine */}
          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <h2 className="text-sm font-bold text-stone-900 mb-3">今日作業流程</h2>
            <div className="space-y-2 text-xs">
              <Link
                to="/m18"
                className="group block rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/70 p-3 hover:border-amber-300 hover:bg-amber-50/35 transition-colors"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-2 font-semibold text-stone-800">
                    <FileSpreadsheet className="h-3.5 w-3.5 text-amber-700" />
                    M18 每日出貨匯出
                  </span>
                  <span className="font-bold text-amber-800 tabular-nums">
                    {m18Uploaded} / {m18Total}
                  </span>
                </div>
                <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[#E7E1D8]">
                  <div
                    style={{ width: `${m18Pct}%` }}
                    className="h-full rounded-full bg-emerald-600 transition-all duration-300"
                  />
                </div>
              </Link>

              <Link
                to="/production-qty"
                className="group flex items-center justify-between rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/70 px-3 py-2.5 hover:border-amber-300 hover:bg-amber-50/35 transition-colors"
              >
                <span className="inline-flex items-center gap-2 font-semibold text-stone-800">
                  <SlidersHorizontal className="h-3.5 w-3.5 text-amber-700" />
                  分店熟包落貨表 · {me.company.instruction_source_label || '管理層'}指示
                </span>
                <span className="text-[11px] font-semibold text-stone-500 group-hover:text-amber-800 tabular-nums shrink-0">
                  {data?.recent_qty_edits?.length
                    ? `最近 ${data.recent_qty_edits[0].cell_count} 格`
                    : '即時編輯'}
                </span>
              </Link>

              <Link
                to="/forecast"
                className="group flex items-center justify-between rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/70 px-3 py-2.5 hover:border-amber-300 hover:bg-amber-50/35 transition-colors"
              >
                <span className="inline-flex items-center gap-2 font-semibold text-stone-800">
                  <BarChart3 className="h-3.5 w-3.5 text-amber-700" />
                  生產預測工作室
                </span>
                <ChevronRight className="h-3.5 w-3.5 text-stone-400 group-hover:text-amber-800 transition-colors" />
              </Link>
            </div>
          </div>

          {/* 4. Compact Single-Line System Health Pill (Replaces 220px static list) */}
          <Link
            to="/settings"
            className={`flex items-center justify-between rounded-2xl border px-4 py-3 text-xs transition-colors ${
              allCoreConnected
                ? 'border-[#E7E1D8] bg-white hover:border-emerald-300'
                : 'border-amber-200 bg-amber-50/60 hover:border-amber-300'
            }`}
          >
            <span className="inline-flex items-center gap-2 font-semibold text-stone-700">
              <CheckCircle2
                className={`h-4 w-4 ${allCoreConnected ? 'text-emerald-600' : 'text-amber-600'}`}
              />
              {allCoreConnected
                ? `系統運作正常 · ${connectedCount}/${coreIntegrations.length} 核心連線`
                : `系統連線狀態 · ${connectedCount}/${coreIntegrations.length} 已連線`}
            </span>
            <span className="text-[11px] font-semibold text-stone-400 hover:text-stone-700">
              檢視設定 →
            </span>
          </Link>
        </div>
      </div>
    </div>
  )
}
