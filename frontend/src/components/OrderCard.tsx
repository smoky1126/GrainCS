import {
  AlertCircle,
  Cake,
  Check,
  Clock,
  Flame,
  Globe,
  MessageCircle,
  Moon,
  PencilLine,
  ShieldCheck,
  StickyNote,
  Store,
  Truck,
} from 'lucide-react'
import { shopBadgeClasses } from '../api'
import type { OrderRecord } from '../types'

interface OrderCardProps {
  order: OrderRecord
  shopColor: string
  onSelect: (order: OrderRecord) => void
  onToggleKitchenCheck: (order: OrderRecord, e: React.MouseEvent) => void
}

function parseDisplayLine(line: string): { name: string; qty: string } {
  const m = line.trim().match(/^(.*?)\s+(\d+)$/)
  if (m) {
    return { name: m[1].trim(), qty: m[2] }
  }
  return { name: line.trim(), qty: '' }
}

function formatShopDisplay(order: OrderRecord): string {
  if (order.dispatch_shop) {
    return order.dispatch_shop.endsWith('送貨')
      ? order.dispatch_shop
      : `${order.dispatch_shop}送貨`
  }
  return order.shop_label || order.shop_code || '未分配'
}

export function OrderCard({ order, shopColor, onSelect, onToggleKitchenCheck }: OrderCardProps) {
  const isFulfilled = order.fulfillment_status.toLowerCase() === 'fulfilled'
  const isUnpaid = order.payment_status.toUpperCase() !== 'PAID'
  const parsedItems = (order.display_items ? order.display_items.split('\n').filter(Boolean) : []).map(
    parseDisplayLine,
  )

  // Preserves all 3 AppSheet visual priority rules with calm editorial contrast
  const cardSurface = order.has_mooncake_and_cake
    ? 'border-rose-200 ring-1 ring-rose-100/90 bg-gradient-to-b from-rose-50/45 to-white'
    : order.has_mooncake
      ? 'border-amber-200/90 bg-gradient-to-b from-amber-50/35 to-white'
      : 'border-[#E7E1D8] bg-white'

  const topBarColor = order.has_mooncake_and_cake
    ? 'bg-rose-500'
    : order.has_mooncake
      ? 'bg-amber-500'
      : order.is_large_order
        ? 'bg-orange-500'
        : order.kitchen_checked
          ? 'bg-emerald-500'
          : 'bg-transparent'

  return (
    <article
      onClick={() => onSelect(order)}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onSelect(order)
        }
      }}
      className={`group relative flex flex-col justify-between overflow-hidden rounded-2xl border shadow-[0_1px_2px_rgba(28,25,23,0.04)] transition-all duration-150 hover:-translate-y-0.5 hover:shadow-[0_10px_24px_rgba(28,25,23,0.07)] hover:border-amber-300/90 cursor-pointer ${cardSurface} ${
        isFulfilled ? 'opacity-65' : ''
      }`}
    >
      {/* 3px semantic status ribbon */}
      <div className={`h-[3px] w-full ${topBarColor}`} />

      <div className="p-4 flex-1 flex flex-col">
        {/* Top Metadata: Date/Time + Shop Pill */}
        <div className="flex items-center justify-between gap-2 mb-2.5">
          <div className="flex items-center gap-1.5 text-xs min-w-0">
            <span className="font-semibold text-stone-700 tabular-nums shrink-0">
              {order.pickup_date || '未指定日期'}
            </span>
            {order.time_slot && (
              <span className="inline-flex items-center gap-1 rounded-md bg-[#F5F0E8] px-1.5 py-0.5 text-[11px] font-medium text-stone-600 tabular-nums truncate">
                <Clock className="h-3 w-3 text-stone-400 shrink-0" />
                {order.time_slot}
              </span>
            )}
          </div>
          <span
            className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${shopBadgeClasses(
              shopColor,
            )}`}
          >
            {order.fulfillment_method === 'delivery' && <Truck className="h-3 w-3" />}
            {formatShopDisplay(order)}
          </span>
        </div>

        {/* Order Number + Key Badges + Kitchen Check Toggle */}
        <div className="flex items-start justify-between gap-2 mb-3">
          <div className="flex items-center gap-1.5 flex-wrap min-w-0">
            {order.has_mooncake_and_cake && <Cake className="h-4.5 w-4.5 text-rose-600 shrink-0" />}
            {!order.has_mooncake_and_cake && order.has_mooncake && (
              <Moon className="h-4 w-4 text-amber-600 shrink-0" />
            )}
            <h3
              className={`tabular-nums tracking-tight leading-none ${
                order.has_mooncake_and_cake
                  ? 'text-[21px] font-bold text-rose-600 underline decoration-rose-400 decoration-2 underline-offset-4'
                  : order.has_mooncake
                    ? 'text-[19px] font-bold text-amber-800 underline decoration-amber-400 underline-offset-4'
                    : 'text-[19px] font-bold text-stone-900'
              } ${isFulfilled ? 'line-through text-stone-400' : ''}`}
            >
              {order.order_name}
            </h3>

            {order.is_large_order && (
              <span className="inline-flex items-center gap-0.5 rounded-full bg-orange-100 px-2 py-0.5 text-[11px] font-bold text-orange-800 tabular-nums">
                <Flame className="h-3 w-3" /> 大單 · {order.total_units}
              </span>
            )}
            {isUnpaid && (
              <span className="inline-flex items-center rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-bold text-rose-700">
                未付款
              </span>
            )}
            {order.has_manual_override && (
              <span
                title="CS 已人工修正並鎖定，不會被自動同步覆蓋"
                className="inline-flex items-center gap-0.5 rounded-full bg-sky-50 border border-sky-200 px-1.5 py-0.5 text-[10px] font-bold text-sky-700"
              >
                <ShieldCheck className="h-3 w-3" /> 已修正
              </span>
            )}
            {order.has_inbox_contact && (
              <span
                title={`客人曾透過 ${(order.inbox_channels || []).join(' / ') || '訊息'} 聯絡我們，請點開查看是否有額外要求`}
                className="inline-flex items-center gap-0.5 rounded-full bg-emerald-50 border border-emerald-200 px-1.5 py-0.5 text-[10px] font-bold text-emerald-700"
              >
                <MessageCircle className="h-3 w-3" /> 曾聯絡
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
                className="inline-flex items-center gap-0.5 rounded-full bg-violet-50 border border-violet-200 px-1.5 py-0.5 text-[10px] font-bold text-violet-700 max-w-[160px]"
              >
                <PencilLine className="h-2.5 w-2.5 shrink-0" />
                <span className="truncate">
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
                className="inline-flex items-center gap-0.5 rounded-full bg-teal-50 border border-teal-200 px-1.5 py-0.5 text-[10px] font-bold text-teal-700 max-w-[150px]"
              >
                <Store className="h-2.5 w-2.5 shrink-0" />
                <span className="truncate">
                  {order.created_by_staff ? `POS · ${order.created_by_staff}` : '門市 POS'}
                </span>
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={(e) => onToggleKitchenCheck(order, e)}
            title={order.kitchen_checked ? '取消廚房已備貨' : '標記廚房已備貨'}
            className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold transition-all ${
              order.kitchen_checked
                ? 'bg-emerald-600 text-white shadow-2xs hover:bg-emerald-700'
                : 'border border-[#E7E1D8] bg-[#FAF8F5] text-stone-600 hover:border-emerald-400 hover:bg-emerald-50 hover:text-emerald-700'
            }`}
          >
            <Check className="h-3.5 w-3.5" />
            <span>{order.kitchen_checked ? '已備貨' : '備貨'}</span>
          </button>
        </div>

        {/* Needs CS Check Alert Banner */}
        {order.needs_check_reasons && (
          <div className="mb-2.5 flex items-start gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[11px] font-semibold text-rose-700 leading-snug">
            <AlertCircle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
            <span>待核對：{order.needs_check_reasons}</span>
          </div>
        )}

        {/* Birthday Plate Callout */}
        {order.birthday_plate && (
          <div className="mb-2.5 rounded-xl border border-amber-200/90 border-l-[3px] border-l-amber-600 bg-amber-50/70 px-3 py-2">
            <div className="inline-flex items-center gap-1 text-[10px] font-bold tracking-wide text-amber-800 mb-0.5">
              <Cake className="h-3 w-3" />
              生日牌
            </div>
            <p className="text-[13px] font-semibold text-stone-900 whitespace-pre-wrap leading-snug">
              {order.birthday_plate}
            </p>
          </div>
        )}

        {/* Structured Right-Aligned Qty Items List */}
        <div className="rounded-xl bg-[#FAF8F5] border border-[#E7E1D8]/70 px-3 py-2 space-y-1.5 flex-1">
          {parsedItems.slice(0, 5).map((item, i) => (
            <div key={i} className="flex items-start justify-between gap-2 text-[13px] leading-snug">
              <span className="text-stone-800 font-medium break-words">{item.name}</span>
              {item.qty && (
                <span className="shrink-0 rounded-md bg-white border border-[#E7E1D8] px-1.5 py-0.5 text-[11px] font-bold text-stone-700 tabular-nums">
                  × {item.qty}
                </span>
              )}
            </div>
          ))}
          {parsedItems.length > 5 && (
            <div className="pt-0.5 text-[11px] font-semibold text-amber-800">
              + 查看其餘 {parsedItems.length - 5} 款項目
            </div>
          )}
        </div>

        {/* Footer Notes */}
        {(order.customer_note || order.internal_note) && (
          <div className="mt-2.5 pt-2.5 border-t border-[#E7E1D8]/70 space-y-1.5 text-xs">
            {order.customer_note && (
              <p className="line-clamp-2 flex items-start gap-1.5 text-stone-500 leading-relaxed">
                <StickyNote className="h-3.5 w-3.5 text-stone-400 shrink-0 mt-0.5" />
                <span>{order.customer_note}</span>
              </p>
            )}
            {order.internal_note && (
              <p className="line-clamp-1 font-semibold text-amber-900 bg-amber-50/80 border border-amber-200/70 rounded-lg px-2 py-1">
                CS：{order.internal_note}
              </p>
            )}
          </div>
        )}
      </div>
    </article>
  )
}
