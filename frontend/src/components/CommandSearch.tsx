import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Search, X } from 'lucide-react'
import { api } from '../api'
import type { OrderRecord } from '../types'

interface CommandSearchProps {
  open: boolean
  onClose: () => void
  onSelectOrder: (order: OrderRecord) => void
}

export function CommandSearch({ open, onClose, onSelectOrder }: CommandSearchProps) {
  const [q, setQ] = useState('')

  useEffect(() => {
    if (!open) setQ('')
  }, [open])

  const { data } = useQuery({
    queryKey: ['quick-search', q],
    queryFn: () => api.listOrders({ slice: 'all', q: q.trim(), limit: 12 }),
    enabled: open && q.trim().length >= 1,
  })

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-stone-900/40 pt-[12vh] px-4 backdrop-blur-[2px]">
      <div className="fixed inset-0" onClick={onClose} />
      <div className="relative z-10 w-full max-w-xl overflow-hidden rounded-2xl border border-stone-200 bg-white shadow-2xl">
        <div className="flex items-center gap-3 border-b border-stone-100 px-4 py-3.5">
          <Search className="h-5 w-5 text-amber-600 shrink-0" />
          <input
            autoFocus
            type="text"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="快速搜尋訂單編號 (#12573)、SKU (G004)、生日牌、產品名或電話…"
            className="w-full text-sm text-stone-900 placeholder:text-stone-400 focus:outline-none"
          />
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-96 overflow-y-auto divide-y divide-stone-100">
          {!q.trim() ? (
            <div className="px-4 py-8 text-center text-xs text-stone-400">
              輸入任何關鍵字即可以 SQLite FTS5 毫秒級搜尋全部訂單
            </div>
          ) : data?.orders.length === 0 ? (
            <div className="px-4 py-8 text-center text-sm text-stone-400">
              找不到符合「{q}」的訂單
            </div>
          ) : (
            data?.orders.map((order) => (
              <button
                key={order.shopify_order_id}
                type="button"
                onClick={() => {
                  onSelectOrder(order)
                  onClose()
                }}
                className="w-full text-left px-4 py-3 hover:bg-amber-50/70 transition-colors flex items-start justify-between gap-3"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-stone-900 tabular-nums">{order.order_name}</span>
                    <span className="text-xs font-medium text-stone-500 tabular-nums">
                      {order.pickup_date}
                    </span>
                    <span className="text-xs rounded-full bg-stone-100 px-2 py-0.5 text-stone-600">
                      {order.shop_label}
                    </span>
                  </div>
                  <p className="text-xs text-stone-500 truncate mt-1">
                    {order.display_items.replace(/\n/g, ' · ')}
                  </p>
                  {order.birthday_plate && (
                    <p className="text-xs text-amber-800 font-medium truncate mt-0.5">
                      🎂 {order.birthday_plate}
                    </p>
                  )}
                </div>
                <span className="text-xs font-semibold text-stone-400 shrink-0">
                  {order.payment_status}
                </span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
