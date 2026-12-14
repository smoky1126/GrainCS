import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  Cake,
  CalendarDays,
  CheckCircle2,
  Clock,
  FileDown,
  Flame,
  Package,
  RefreshCw,
} from 'lucide-react'
import { api, shopDotColor } from '../api'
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

function getTimeGreetingZh(): string {
  const hr = new Date().getHours()
  if (hr >= 5 && hr < 12) return '早安'
  if (hr >= 12 && hr < 18) return '午安'
  if (hr >= 18 && hr < 23) return '晚上好'
  return '夜深了'
}

export function Dashboard({ me, refDate, onRefDateChange, onSelectOrder }: DashboardProps) {
  const { data, isLoading, refetch, isFetching } = useQuery({
    queryKey: ['dashboard', refDate],
    queryFn: () => api.getDashboard(refDate || undefined),
  })

  const { data: todayOrders } = useQuery({
    queryKey: ['orders', 'today', '', '', false, false, refDate],
    queryFn: () => api.listOrders({ slice: 'today', refDate: refDate || undefined, limit: 30 }),
  })

  const { data: upcomingLarge } = useQuery({
    queryKey: ['orders', 'upcoming', '', '', true, false, refDate],
    queryFn: () =>
      api.listOrders({ slice: 'upcoming', largeOnly: true, refDate: refDate || undefined, limit: 8 }),
  })

  const maxOrders = Math.max(1, ...(data?.next_7_days.map((d) => d.orders) || [1]))
  const shopColorMap = Object.fromEntries(me.shops.map((s) => [s.code, s.color]))
  const todayPlates = (todayOrders?.orders || []).filter((o) => Boolean(o.birthday_plate))

  const todayCount = data?.counts.today ?? 0
  const uncheckedToday = Math.max(0, todayCount - (data?.counts.today_checked ?? 0))

  return (
    <div className="space-y-6">
      {/* Warm Editorial Morning Briefing Banner */}
      <div className="rounded-3xl border border-[#E7E1D8] bg-gradient-to-br from-white via-white to-amber-50/60 p-6 shadow-[0_2px_10px_rgba(28,25,23,0.03)]">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full bg-amber-100/80 px-3 py-1 text-[11px] font-bold text-amber-900">
              <span>{data?.reference_date || '—'}</span>
              <span>·</span>
              <span>{formatWeekdayZh(data?.reference_date || '')}</span>
            </div>
            <h1 className="mt-2.5 text-2xl sm:text-3xl font-bold tracking-tight text-stone-900">
              {getTimeGreetingZh()}，{me.user.name}
            </h1>
            <p className="mt-1 text-sm text-stone-600">
              今日共有{' '}
              <strong className="text-stone-900 tabular-nums">{todayCount}</strong> 張已付款訂單（
              <strong className="text-amber-800 tabular-nums">{uncheckedToday}</strong> 張待備貨）、明日{' '}
              <strong className="text-stone-900 tabular-nums">{data?.counts.tomorrow ?? 0}</strong>{' '}
              張，未付款待跟進{' '}
              <strong className="text-rose-600 tabular-nums">{data?.counts.unpaid ?? 0}</strong> 張。
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs shadow-2xs">
              <CalendarDays className="h-3.5 w-3.5 text-amber-600" />
              <span className="text-stone-400">基準日</span>
              <input
                type="date"
                value={refDate || data?.reference_date || ''}
                onChange={(e) => onRefDateChange(e.target.value)}
                className="font-semibold text-stone-800 focus:outline-none tabular-nums"
              />
            </div>

            <a
              href={`/api/orders/export/kitchen-pdf?target_date=${encodeURIComponent(
                refDate || data?.reference_date || 'today',
              )}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 transition-colors"
            >
              <FileDown className="h-3.5 w-3.5" />
              列印今日廚房單 (PDF)
            </a>

            <button
              type="button"
              onClick={() => refetch()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-stone-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? 'animate-spin text-amber-600' : ''}`} />
              更新
            </button>
          </div>
        </div>
      </div>

      {/* 4 Crisp KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Link
          to="/orders?slice=today"
          className="group rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)] transition-all hover:-translate-y-0.5 hover:border-amber-300 hover:shadow-md"
        >
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>今日訂單</span>
            <span className="rounded-lg bg-amber-50 p-1.5 text-amber-700">
              <Package className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-bold text-stone-900 tabular-nums">
              {isLoading ? '—' : todayCount}
            </span>
            <span className="text-xs font-semibold text-emerald-700 tabular-nums">
              已備貨 {data?.counts.today_checked ?? 0}
            </span>
          </div>
          <div className="mt-3 text-xs font-semibold text-amber-700 inline-flex items-center gap-1 group-hover:translate-x-0.5 transition-transform">
            查看今日卡片 <ArrowRight className="h-3 w-3" />
          </div>
        </Link>

        <Link
          to="/orders?slice=tomorrow"
          className="group rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)] transition-all hover:-translate-y-0.5 hover:border-sky-300 hover:shadow-md"
        >
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>明日預備 ({data?.tomorrow_date?.slice(5) || ''})</span>
            <span className="rounded-lg bg-sky-50 p-1.5 text-sky-700">
              <Clock className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-bold text-stone-900 tabular-nums">
              {isLoading ? '—' : data?.counts.tomorrow ?? 0}
            </span>
            <span className="text-xs text-stone-400">張已付款</span>
          </div>
          <div className="mt-3 text-xs font-semibold text-sky-700 inline-flex items-center gap-1 group-hover:translate-x-0.5 transition-transform">
            檢查明日單 <ArrowRight className="h-3 w-3" />
          </div>
        </Link>

        <Link
          to="/orders?slice=unpaid"
          className="group rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)] transition-all hover:-translate-y-0.5 hover:border-rose-300 hover:shadow-md"
        >
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>未付款待跟進</span>
            <span className="rounded-lg bg-rose-50 p-1.5 text-rose-600">
              <AlertTriangle className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span
              className={`text-3xl font-bold tabular-nums ${
                (data?.counts.unpaid ?? 0) > 0 ? 'text-rose-600' : 'text-stone-900'
              }`}
            >
              {isLoading ? '—' : data?.counts.unpaid ?? 0}
            </span>
            <span className="text-xs text-stone-400">PENDING</span>
          </div>
          <div className="mt-3 text-xs font-semibold text-rose-600 inline-flex items-center gap-1 group-hover:translate-x-0.5 transition-transform">
            跟進付款 <ArrowRight className="h-3 w-3" />
          </div>
        </Link>

        <Link
          to="/orders?slice=upcoming"
          className="group rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)] transition-all hover:-translate-y-0.5 hover:border-orange-300 hover:shadow-md"
        >
          <div className="flex items-center justify-between text-xs font-semibold text-stone-500">
            <span>未來待完成總量</span>
            <span className="rounded-lg bg-orange-50 p-1.5 text-orange-600">
              <Flame className="h-4 w-4" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span className="text-3xl font-bold text-stone-900 tabular-nums">
              {isLoading ? '—' : data?.counts.upcoming ?? 0}
            </span>
            <span className="text-xs font-semibold text-orange-700 tabular-nums">
              大單 {data?.counts.upcoming_large ?? 0}
            </span>
          </div>
          <div className="mt-3 text-xs text-stone-500 tabular-nums">
            月餅+蛋糕警示：{data?.counts.upcoming_mooncake_cake ?? 0} 張
          </div>
        </Link>
      </div>

      {/* Main Analytics + Action Glance */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Left 2 Cols: 7-Day Chart + Today's Birthday Plates & Upcoming Large Orders */}
        <div className="lg:col-span-2 space-y-5">
          {/* 7-Day Volume Chart */}
          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <div className="flex items-center justify-between mb-5">
              <div>
                <h2 className="text-base font-bold text-stone-900">未來 7 日取貨 / 送貨單量</h2>
                <p className="text-xs text-stone-400 mt-0.5">點擊任何日期柱可切換檢視 · SQLite 毫秒級統計</p>
              </div>
              <span className="rounded-full bg-[#FAF8F5] border border-[#E7E1D8] px-3 py-1 text-xs font-semibold text-stone-600 tabular-nums">
                歷史總單：{data?.counts.all ?? 0}
              </span>
            </div>

            <div className="grid grid-cols-7 gap-3 items-end h-44 pt-4">
              {(data?.next_7_days || []).map((day, idx) => {
                const pct = Math.max(8, Math.round((day.orders / maxOrders) * 100))
                const shortDate = day.date.slice(5)
                const wd = WEEKDAYS_ZH[new Date(`${day.date}T00:00:00`).getDay()]
                return (
                  <button
                    key={day.date}
                    type="button"
                    onClick={() => onRefDateChange(day.date)}
                    title={`${day.date}：${day.orders} 張單 / ${day.units} 件`}
                    className="group flex flex-col items-center gap-1.5 h-full justify-end"
                  >
                    <span className="text-xs font-bold text-stone-700 tabular-nums">
                      {day.orders}
                    </span>
                    <div className="w-full max-w-12 flex-1 flex items-end">
                      <div
                        style={{ height: `${pct}%` }}
                        className={`w-full rounded-t-xl transition-all duration-200 ${
                          idx === 0
                            ? 'bg-gradient-to-t from-amber-700 to-amber-500 shadow-xs'
                            : 'bg-amber-200/80 group-hover:bg-amber-400'
                        }`}
                      />
                    </div>
                    <div className="text-center leading-tight">
                      <div className="text-[11px] font-semibold text-stone-700 tabular-nums">
                        {idx === 0 ? '今日' : shortDate}
                      </div>
                      <div className="text-[10px] text-stone-400">({wd})</div>
                    </div>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Quick Attention Row: Today's Birthday Plates + Upcoming Large Orders */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5">
              <div className="flex items-center justify-between mb-3">
                <h3 className="text-sm font-bold text-stone-900 flex items-center gap-1.5">
                  <Cake className="h-4 w-4 text-amber-600" />
                  今日生日牌清單
                </h3>
                <span className="text-xs font-bold text-amber-800 bg-amber-100 rounded-full px-2 py-0.5 tabular-nums">
                  {todayPlates.length}
                </span>
              </div>
              {todayPlates.length ? (
                <div className="space-y-2">
                  {todayPlates.map((o) => (
                    <button
                      key={o.shopify_order_id}
                      type="button"
                      onClick={() => onSelectOrder(o)}
                      className="w-full text-left rounded-xl border border-amber-200/70 bg-amber-50/50 px-3 py-2 hover:bg-amber-50 transition-colors"
                    >
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-bold text-stone-900 tabular-nums">{o.order_name}</span>
                        <span className="text-stone-500">{o.shop_label}</span>
                      </div>
                      <div className="text-xs font-semibold text-amber-950 mt-0.5 line-clamp-2">
                        {o.birthday_plate}
                      </div>
                    </button>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-stone-400 py-5 text-center">今日暫無需要製作的生日牌</p>
              )}
            </div>

            <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5">
              <div className="flex items-center justify-between mb-3">
                <h3 className="text-sm font-bold text-stone-900 flex items-center gap-1.5">
                  <Flame className="h-4 w-4 text-orange-500" />
                  即將到來的大單提醒
                </h3>
                <span className="text-xs font-bold text-orange-800 bg-orange-100 rounded-full px-2 py-0.5 tabular-nums">
                  {upcomingLarge?.total ?? 0}
                </span>
              </div>
              {upcomingLarge?.orders.length ? (
                <div className="space-y-2">
                  {upcomingLarge.orders.slice(0, 4).map((o) => (
                    <button
                      key={o.shopify_order_id}
                      type="button"
                      onClick={() => onSelectOrder(o)}
                      className="w-full text-left rounded-xl border border-orange-200/70 bg-orange-50/40 px-3 py-2 hover:bg-orange-50 transition-colors"
                    >
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-bold text-stone-900 tabular-nums">
                          {o.order_name} · {o.pickup_date.slice(5)}
                        </span>
                        <span className="font-bold text-orange-800 tabular-nums">
                          {o.total_units} 件
                        </span>
                      </div>
                      <div className="text-xs text-stone-600 truncate mt-0.5">
                        {o.shop_label} · {o.display_items.replace(/\n/g, ' / ')}
                      </div>
                    </button>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-stone-400 py-5 text-center">未來幾日暫無大單</p>
              )}
            </div>
          </div>
        </div>

        {/* Right Col: Shop Distribution + System Integrations */}
        <div className="space-y-5">
          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5">
            <h2 className="text-sm font-bold text-stone-900 mb-3">分店 / 送貨分佈（今日及之後）</h2>
            {data?.upcoming_by_shop.length ? (
              <div className="space-y-2">
                {data.upcoming_by_shop.map((row) => (
                  <Link
                    key={row.shop_label}
                    to={`/orders?slice=upcoming&shop=${encodeURIComponent(row.shop_code)}`}
                    className="flex items-center justify-between rounded-xl px-3 py-2 hover:bg-[#FAF8F5] transition-colors"
                  >
                    <div className="flex items-center gap-2.5 text-sm font-medium text-stone-800">
                      <span
                        className={`h-2.5 w-2.5 rounded-full ${shopDotColor(
                          shopColorMap[row.shop_code] || 'stone',
                        )}`}
                      />
                      <span>{row.shop_label}</span>
                    </div>
                    <span className="rounded-lg bg-[#FAF8F5] border border-[#E7E1D8] px-2.5 py-0.5 text-xs font-bold text-stone-700 tabular-nums">
                      {row.order_count}
                    </span>
                  </Link>
                ))}
              </div>
            ) : (
              <p className="text-xs text-stone-400 py-4 text-center">暫無即將到來訂單</p>
            )}
          </div>

          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5">
            <h2 className="text-sm font-bold text-stone-900 mb-3">每日出貨與生產捷徑</h2>
            <div className="space-y-2 text-xs">
              <Link
                to="/m18"
                className="flex items-center justify-between rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/60 px-3 py-2.5 hover:border-amber-300 hover:bg-amber-50/40 transition-colors"
              >
                <span className="font-semibold text-stone-800">M18 每日匯出進度</span>
                <span className="font-bold text-amber-800 tabular-nums">
                  {data?.m18_today?.uploaded ?? 0} / {data?.m18_today?.total ?? 15} 已上傳
                </span>
              </Link>
              <Link
                to="/production-qty"
                className="flex items-center justify-between rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/60 px-3 py-2.5 hover:border-amber-300 hover:bg-amber-50/40 transition-colors"
              >
                <span className="font-semibold text-stone-800">
                  分店熟包落貨表 / {me.company.instruction_source_label || '管理層'}指示
                </span>
                <span className="font-semibold text-stone-500">
                  {data?.recent_qty_edits?.length
                    ? `最近 ${data.recent_qty_edits[0].cell_count} 格`
                    : '即時編輯'}
                </span>
              </Link>
              <Link
                to="/forecast"
                className="flex items-center justify-between rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/60 px-3 py-2.5 hover:border-amber-300 hover:bg-amber-50/40 transition-colors"
              >
                <span className="font-semibold text-stone-800">生產預測工作室 (prod_cal)</span>
                <span className="font-semibold text-amber-700">開啟 →</span>
              </Link>
            </div>
          </div>

          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5">
            <h2 className="text-sm font-bold text-stone-900 mb-3">自動同步狀態</h2>
            <div className="space-y-2.5 text-xs">
              {[
                { label: 'Shopify Webhook 即時入單', on: me.integrations.shopify_webhook },
                { label: 'Shopify Admin API 校對', on: me.integrations.shopify_admin },
                { label: 'AppSheet 雙向鏡像 (Zapiet Sync)', on: me.integrations.appsheet_sheet_mirror },
                { label: '分店熟包落貨表_v3 連線', on: Boolean(me.integrations.production_qty_sheet) },
                { label: '出貨 Google Sheet 資料夾', on: Boolean(me.integrations.shipping_drive) },
              ].map((item) => (
                <div key={item.label} className="flex items-center justify-between">
                  <span className="text-stone-600">{item.label}</span>
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-semibold ${
                      item.on
                        ? 'bg-emerald-50 text-emerald-700'
                        : 'bg-stone-100 text-stone-500'
                    }`}
                  >
                    <CheckCircle2 className="h-3 w-3" />
                    {item.on ? '已連線' : '待設定'}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
