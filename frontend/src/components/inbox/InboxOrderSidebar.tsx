import { Cake, CheckCircle2, Loader2, Package } from 'lucide-react'
import { EmptyState } from '../ui'
import type { InboxMatchedOrder, OrderRecord } from '../../types'
import { formatInboxPaymentBadge } from './constants'

interface InboxOrderSidebarProps {
  matchedOrders: InboxMatchedOrder[]
  activeThreadId: number | null
  confirmingPayment: boolean
  onConfirmPayment: (shopifyOrderId: string) => void
  onSelectOrder: (order: OrderRecord) => void
}

export function InboxOrderSidebar({
  matchedOrders,
  activeThreadId,
  confirmingPayment,
  onConfirmPayment,
  onSelectOrder,
}: InboxOrderSidebarProps) {
  return (
    <section className="rounded-2xl border border-[#E7E1D8] bg-white flex flex-col overflow-hidden h-full min-h-0 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
      <div className="px-4 py-3 border-b border-[#E7E1D8] bg-[#FAF8F5]/75 shrink-0">
        <h3 className="text-xs font-bold text-stone-900 flex items-center gap-1.5">
          <Package className="h-4 w-4 text-amber-700" />
          客人實時 Shopify 訂單
          {matchedOrders.length > 0 && (
            <span className="ml-auto rounded-full bg-[#F2EADF] px-2 py-0.5 text-[10px] font-bold text-amber-900 tabular-nums">
              {matchedOrders.length}
            </span>
          )}
        </h3>
        <p className="text-[11px] text-stone-400 mt-0.5">
          自動按電郵、+852 電話或訂單編號配對
        </p>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto p-3.5 space-y-3">
        {!matchedOrders.length ? (
          <EmptyState
            icon={<Package className="h-5 w-5" />}
            title="暫未配對到相關訂單"
            description="若客人提供訂單編號（如 #15820）或下單電話，系統會自動顯示訂單摘要。"
            className="border-0 bg-transparent py-10"
          />
        ) : (
          matchedOrders.map((o) => {
            const isPending = o.payment_status.toUpperCase() === 'PENDING'
            const pay = formatInboxPaymentBadge(o.payment_status)
            return (
              <div
                key={o.shopify_order_id}
                className={`rounded-2xl border p-3.5 space-y-2.5 ${
                  isPending ? 'border-rose-200 bg-rose-50/35' : 'border-[#E7E1D8] bg-[#FAF8F5]/60'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectOrder(o as unknown as OrderRecord)}
                    className="font-bold text-sm text-amber-800 hover:underline tabular-nums"
                  >
                    {o.order_name}
                  </button>
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${pay.cls}`}
                  >
                    {pay.text}
                  </span>
                </div>

                <div className="text-[11px] text-stone-600 space-y-1">
                  <div className="font-semibold text-stone-800 tabular-nums">
                    {o.pickup_date || '未指定日期'} {o.time_slot} · {o.shop_label}
                  </div>
                  <div className="whitespace-pre-line text-stone-600 line-clamp-4 leading-relaxed">
                    {o.display_items}
                  </div>
                  {o.birthday_plate && (
                    <div className="inline-flex items-start gap-1 text-amber-900 font-semibold bg-amber-50/80 border border-amber-200/70 rounded-lg px-2 py-1 w-full">
                      <Cake className="h-3 w-3 shrink-0 mt-0.5 text-amber-700" />
                      <span className="break-words">{o.birthday_plate}</span>
                    </div>
                  )}
                </div>

                <div className="pt-0.5 flex flex-col gap-1.5">
                  {isPending && activeThreadId && (
                    <button
                      type="button"
                      disabled={confirmingPayment}
                      onClick={() => onConfirmPayment(o.shopify_order_id)}
                      className="w-full inline-flex items-center justify-center gap-1.5 rounded-xl bg-emerald-700 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-800 disabled:opacity-50 transition-colors"
                    >
                      {confirmingPayment ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5" />
                      )}
                      確認入數 → 標記已付款並草擬回覆
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => onSelectOrder(o as unknown as OrderRecord)}
                    className="w-full rounded-xl border border-[#E7E1D8] bg-white py-1.5 text-[11px] font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
                  >
                    開啟訂單詳情 / 修改
                  </button>
                </div>
              </div>
            )
          })
        )}
      </div>
    </section>
  )
}
