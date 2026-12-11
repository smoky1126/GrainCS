import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  Flame,
  Loader2,
  PencilLine,
  RotateCcw,
  Save,
  Sheet,
  ShieldCheck,
  X,
} from 'lucide-react'
import { api, shopBadgeClasses } from '../api'
import type { ShopMeta, UserRole } from '../types'

interface OrderDrawerProps {
  orderId: string | null
  shops: ShopMeta[]
  userRole: UserRole
  onClose: () => void
}

const FIELD_LABELS_ZH: Record<string, string> = {
  pickup_date: '取貨日期',
  time_slot: '取貨時段',
  shop_label: '店鋪 / 送貨',
  shop_code: '分店代碼',
  birthday_plate: '生日牌',
  customer_note: '訂單備註',
  payment_status: '付款狀態',
  fulfillment_status: '出貨狀態',
  fulfillment_method: '取貨方式',
}

export function OrderDrawer({ orderId, shops, userRole, onClose }: OrderDrawerProps) {
  const qc = useQueryClient()
  const [pickupDate, setPickupDate] = useState('')
  const [timeSlot, setTimeSlot] = useState('')
  const [shopLabel, setShopLabel] = useState('')
  const [birthdayPlate, setBirthdayPlate] = useState('')
  const [customerNote, setCustomerNote] = useState('')
  const [paymentStatus, setPaymentStatus] = useState('PAID')
  const [fulfillmentStatus, setFulfillmentStatus] = useState('unfulfilled')
  const [internalNote, setInternalNote] = useState('')
  const [dispatchShop, setDispatchShop] = useState('')
  const [statusMsg, setStatusMsg] = useState<{ text: string; tone: 'ok' | 'info' } | null>(null)
  const [copied, setCopied] = useState(false)

  const canEditCs = userRole === 'admin' || userRole === 'cs'

  const { data, isLoading } = useQuery({
    queryKey: ['order-detail', orderId],
    queryFn: () => api.getOrderDetail(orderId!),
    enabled: Boolean(orderId),
  })

  useEffect(() => {
    if (data?.order) {
      const o = data.order
      setPickupDate(o.pickup_date || '')
      setTimeSlot(o.time_slot || '')
      setShopLabel(o.shop_label || '')
      setBirthdayPlate(o.birthday_plate || '')
      setCustomerNote(o.customer_note || '')
      setPaymentStatus(o.payment_status || 'PAID')
      setFulfillmentStatus(o.fulfillment_status || 'unfulfilled')
      setInternalNote(o.internal_note || '')
      setDispatchShop(o.dispatch_shop || '')
      setStatusMsg(null)
      setCopied(false)
    }
  }, [data?.order])

  const patchMut = useMutation({
    mutationFn: (payload: Parameters<typeof api.patchOrder>[1]) => api.patchOrder(orderId!, payload),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      qc.invalidateQueries({ queryKey: ['order-detail', orderId] })
      if (res.sheet_sync?.synced) {
        setStatusMsg({
          text: `✓ 已儲存並即時同步至 AppSheet 試算表 (第 ${res.sheet_sync.row} 列)`,
          tone: 'ok',
        })
      } else if (res.sheet_sync?.status === 'pending_google_config') {
        setStatusMsg({
          text: '✓ 已儲存並鎖定修正（連線 Google Service Account 後將自動同步至 AppSheet）',
          tone: 'info',
        })
      } else {
        setStatusMsg({ text: '✓ 已儲存變更', tone: 'ok' })
      }
      setTimeout(() => setStatusMsg(null), 4000)
    },
  })

  const resolveMut = useMutation({
    mutationFn: (decision: 'accept_shopify' | 'keep_cs') => api.resolveConflict(orderId!, decision),
    onSuccess: (_res, decision) => {
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      qc.invalidateQueries({ queryKey: ['order-detail', orderId] })
      setStatusMsg({
        text:
          decision === 'accept_shopify'
            ? '✓ 已套用 Shopify 最新資料並解除該欄鎖定'
            : '✓ 已保留 CS 人工修正並忽略 Shopify 差異',
        tone: 'ok',
      })
      setTimeout(() => setStatusMsg(null), 4000)
    },
  })

  if (!orderId) return null

  const order = data?.order
  const shopColor = shops.find((s) => s.code === order?.shop_code)?.color || 'stone'

  const shopLabelPresets = [
    ...shops.map((s) => s.label),
    ...shops
      .filter((s) => s.label.endsWith('自取'))
      .map((s) => s.label.replace('自取', '送貨')),
  ]

  const handleCopySummary = () => {
    if (!order) return
    const lines = [
      `訂單編號：${order.order_name}`,
      `取貨/送貨：${order.pickup_date} ${order.time_slot || ''} · ${order.shop_label}`.trim(),
      `訂購項目：\n${order.display_items}`,
      order.birthday_plate ? `生日牌：${order.birthday_plate}` : '',
      order.customer_note ? `備註：${order.customer_note}` : '',
    ].filter(Boolean)
    navigator.clipboard?.writeText(lines.join('\n'))
    setCopied(true)
    setTimeout(() => setCopied(false), 1800)
  }

  const handleSaveCorrection = (syncToSheet: boolean) => {
    const matchedShop = shops.find(
      (s) => s.label === shopLabel || s.label.replace('自取', '送貨') === shopLabel,
    )
    const isDeliveryLabel = shopLabel.includes('送貨')
    patchMut.mutate({
      pickup_date: pickupDate,
      time_slot: timeSlot,
      shop_code: matchedShop?.code || order?.shop_code,
      shop_label: shopLabel,
      fulfillment_method: isDeliveryLabel ? 'delivery' : 'pickup',
      birthday_plate: birthdayPlate,
      customer_note: customerNote,
      payment_status: paymentStatus,
      fulfillment_status: fulfillmentStatus,
      internal_note: internalNote,
      dispatch_shop: dispatchShop,
      sync_to_sheet: syncToSheet,
    })
  }

  const conflictEntries = order?.shopify_conflicts ? Object.entries(order.shopify_conflicts) : []

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-stone-950/35 backdrop-blur-[2px] animate-fade-in">
      <div className="fixed inset-0" onClick={onClose} />
      <aside className="relative z-10 flex h-full w-full max-w-xl flex-col bg-[#F7F4EF] shadow-2xl border-l border-[#E7E1D8] animate-slide-in-right">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-[#E7E1D8] bg-white px-5 py-4">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="text-xl font-bold text-stone-900 tabular-nums">
              {order?.order_name || '載入中…'}
            </h2>
            {order && (
              <span
                className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${shopBadgeClasses(
                  shopColor,
                )}`}
              >
                {order.shop_label}
              </span>
            )}
            {order?.is_large_order && (
              <span className="inline-flex items-center gap-1 rounded-full bg-orange-100 px-2.5 py-0.5 text-xs font-bold text-orange-800">
                <Flame className="h-3.5 w-3.5" /> 大單 ({order.total_units})
              </span>
            )}
            {order?.has_manual_override && (
              <span className="inline-flex items-center gap-1 rounded-full bg-sky-100 px-2.5 py-0.5 text-[11px] font-bold text-sky-800">
                <ShieldCheck className="h-3.5 w-3.5" /> CS 已鎖定修正
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition-colors"
            aria-label="關閉"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {isLoading || !order ? (
            <div className="flex items-center justify-center py-20 text-stone-500 gap-2">
              <Loader2 className="h-5 w-5 animate-spin text-amber-600" />
              <span>讀取訂單詳情…</span>
            </div>
          ) : (
            <>
              {/* Side-by-Side Shopify Conflict Resolver (Trigger #4) */}
              {canEditCs && conflictEntries.length > 0 && (
                <div className="rounded-2xl border border-amber-300 bg-amber-50 p-4 space-y-3">
                  <div className="text-xs font-bold text-amber-950">
                    ⚡ 偵測到門市/客人在 Shopify 修改了 CS 已鎖定的欄位
                  </div>
                  <div className="space-y-2 text-xs">
                    {conflictEntries.map(([field, pair]) => (
                      <div
                        key={field}
                        className="rounded-xl bg-white border border-amber-200/80 p-2.5 grid grid-cols-2 gap-2"
                      >
                        <div>
                          <div className="text-[10px] font-bold text-stone-400">
                            目前 CS 鎖定（{FIELD_LABELS_ZH[field] || field}）
                          </div>
                          <div className="font-semibold text-stone-800 mt-0.5 break-words">
                            {pair.cs || '（空）'}
                          </div>
                        </div>
                        <div className="border-l border-stone-100 pl-2">
                          <div className="text-[10px] font-bold text-amber-700">Shopify 最新值</div>
                          <div className="font-bold text-amber-950 mt-0.5 break-words">
                            {pair.shopify || '（空）'}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={resolveMut.isPending}
                      onClick={() => resolveMut.mutate('accept_shopify')}
                      className="rounded-xl bg-amber-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-800"
                    >
                      套用 Shopify 最新資料
                    </button>
                    <button
                      type="button"
                      disabled={resolveMut.isPending}
                      onClick={() => resolveMut.mutate('keep_cs')}
                      className="rounded-xl border border-amber-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100/60"
                    >
                      保留 CS 修正
                    </button>
                  </div>
                </div>
              )}

              {/* Needs Check Alert */}
              {order.needs_check_reasons && (
                <div className="rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 flex items-start gap-2.5 text-xs text-rose-800">
                  <AlertCircle className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-bold">待 CS 核對項目</div>
                    <div className="mt-0.5">{order.needs_check_reasons}</div>
                  </div>
                </div>
              )}

              {/* Quick Actions */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => patchMut.mutate({ kitchen_checked: !order.kitchen_checked })}
                  className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition-all ${
                    order.kitchen_checked
                      ? 'bg-emerald-600 text-white hover:bg-emerald-700 shadow-xs'
                      : 'bg-white border border-[#E7E1D8] text-stone-700 hover:border-emerald-400 hover:text-emerald-700'
                  }`}
                >
                  <CheckCircle2 className="h-4 w-4" />
                  {order.kitchen_checked
                    ? `已備貨 (${order.kitchen_checked_by || '廚房'})`
                    : '標記廚房已備貨'}
                </button>

                <button
                  type="button"
                  onClick={handleCopySummary}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:border-amber-400 hover:text-amber-800 transition-colors"
                >
                  {copied ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-emerald-600" />
                      已複製摘要
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      複製給 WhatsApp
                    </>
                  )}
                </button>

                {data?.shopify_admin_url && (
                  <a
                    href={data.shopify_admin_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:border-amber-400 hover:text-amber-800 transition-colors"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    Shopify / Zapiet 核對
                  </a>
                )}
              </div>

              {/* Line Items Table */}
              <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden">
                <div className="border-b border-stone-100 bg-[#FAF8F5] px-4 py-2.5 flex items-center justify-between">
                  <span className="text-xs font-bold text-stone-700">訂購項目明細</span>
                  <span className="text-xs font-semibold text-stone-500 tabular-nums">
                    {order.item_count} 款 · 共 {order.total_units} 件
                  </span>
                </div>
                <table className="w-full text-sm">
                  <tbody className="divide-y divide-stone-100">
                    {data.items.map((it) => (
                      <tr key={it.id} className="hover:bg-stone-50/50">
                        <td className="px-4 py-2.5 font-mono text-xs text-stone-400 w-20">
                          {it.sku || '—'}
                        </td>
                        <td className="px-2 py-2.5">
                          <div className="font-semibold text-stone-900">{it.title_zh || it.title_en}</div>
                          {it.title_en && it.title_en !== it.title_zh && (
                            <div className="text-xs text-stone-400">{it.title_en}</div>
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-right whitespace-nowrap">
                          <span className="inline-flex rounded-lg bg-[#FAF8F5] border border-stone-200 px-2 py-0.5 text-xs font-bold text-stone-900 tabular-nums">
                            × {it.quantity}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* CS Direct Correction & Sync to AppSheet Panel */}
              {canEditCs ? (
                <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4 space-y-3.5 shadow-[0_1px_3px_rgba(28,25,23,0.03)]">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-bold text-stone-900 flex items-center gap-1.5">
                        <PencilLine className="h-4 w-4 text-amber-700" />
                        核對 / 修正訂單資料（同步至 AppSheet）
                      </h3>
                      <p className="text-[11px] text-stone-400 mt-0.5">
                        取代手動改 Google Sheet — 修正後自動鎖定；若門市再改 Shopify 會彈出比對提示
                      </p>
                    </div>
                    {order.has_manual_override && (
                      <button
                        type="button"
                        onClick={() => patchMut.mutate({ clear_overrides: true })}
                        className="inline-flex items-center gap-1 rounded-lg border border-stone-200 px-2 py-1 text-[11px] font-semibold text-stone-500 hover:text-stone-800 hover:bg-stone-50"
                        title="解除人工鎖定，允許下次 Shopify 同步重新覆蓋"
                      >
                        <RotateCcw className="h-3 w-3" /> 解除鎖定
                      </button>
                    )}
                  </div>

                  {statusMsg && (
                    <div
                      className={`rounded-xl px-3 py-2 text-xs font-semibold ${
                        statusMsg.tone === 'ok'
                          ? 'bg-emerald-50 text-emerald-800 border border-emerald-200'
                          : 'bg-sky-50 text-sky-800 border border-sky-200'
                      }`}
                    >
                      {statusMsg.text}
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                        取貨 / 送貨日期
                      </label>
                      <input
                        type="date"
                        value={pickupDate}
                        onChange={(e) => setPickupDate(e.target.value)}
                        className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm font-medium text-stone-800 tabular-nums focus:border-amber-500 focus:bg-white focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                        時段 (選填)
                      </label>
                      <input
                        type="text"
                        value={timeSlot}
                        onChange={(e) => setTimeSlot(e.target.value)}
                        placeholder="例如 13:30-14:30"
                        className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm text-stone-800 tabular-nums focus:border-amber-500 focus:bg-white focus:outline-none"
                      />
                    </div>

                    <div className="col-span-2">
                      <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                        店鋪 / 送貨分店（AppSheet 顯示名稱）
                      </label>
                      <select
                        value={shopLabelPresets.includes(shopLabel) ? shopLabel : '__custom__'}
                        onChange={(e) => {
                          if (e.target.value !== '__custom__') setShopLabel(e.target.value)
                        }}
                        className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm font-medium text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                      >
                        {shopLabelPresets.map((lbl) => (
                          <option key={lbl} value={lbl}>
                            {lbl}
                          </option>
                        ))}
                        {!shopLabelPresets.includes(shopLabel) && (
                          <option value="__custom__">{shopLabel || '未分配'}</option>
                        )}
                      </select>
                    </div>

                    <div>
                      <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                        付款狀態
                      </label>
                      <select
                        value={paymentStatus}
                        onChange={(e) => setPaymentStatus(e.target.value)}
                        className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm font-medium text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                      >
                        <option value="PAID">PAID（已付款）</option>
                        <option value="PENDING">PENDING（未付款）</option>
                        <option value="REFUNDED">REFUNDED（已退款）</option>
                      </select>
                    </div>

                    <div>
                      <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                        出貨 / Hold 狀態
                      </label>
                      <select
                        value={fulfillmentStatus}
                        onChange={(e) => setFulfillmentStatus(e.target.value)}
                        className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm font-medium text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                      >
                        <option value="unfulfilled">unfulfilled（待取貨/出貨）</option>
                        <option value="fulfilled">fulfilled（已完成）</option>
                        <option value="On Hold">On Hold（暫緩生產）</option>
                      </select>
                    </div>
                  </div>

                  <div>
                    <label className="block text-[11px] font-semibold text-amber-800 mb-1">
                      🎂 生日牌內容
                    </label>
                    <textarea
                      rows={2}
                      value={birthdayPlate}
                      onChange={(e) => setBirthdayPlate(e.target.value)}
                      placeholder="留空代表無需生日牌"
                      className="w-full rounded-xl border border-amber-200 bg-amber-50/40 px-3 py-2 text-sm font-semibold text-stone-900 focus:border-amber-500 focus:bg-white focus:outline-none"
                    />
                  </div>

                  <div>
                    <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                      訂單備註（會顯示於 AppSheet 卡片）
                    </label>
                    <textarea
                      rows={2}
                      value={customerNote}
                      onChange={(e) => setCustomerNote(e.target.value)}
                      className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                    />
                  </div>

                  <div>
                    <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                      CS 內部備註（只供 CS 查看，例如 Lalamove 報價）
                    </label>
                    <input
                      type="text"
                      value={internalNote}
                      onChange={(e) => setInternalNote(e.target.value)}
                      placeholder="例如：Lalamove $85 · 客人已確認改時間"
                      className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                    />
                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <button
                      type="button"
                      disabled={patchMut.isPending}
                      onClick={() => handleSaveCorrection(true)}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2.5 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-60 transition-colors"
                    >
                      <Sheet className="h-3.5 w-3.5" />
                      儲存並同步至 AppSheet
                    </button>
                    <button
                      type="button"
                      disabled={patchMut.isPending}
                      onClick={() => handleSaveCorrection(false)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2.5 text-xs font-semibold text-stone-700 hover:bg-stone-50 disabled:opacity-60 transition-colors"
                    >
                      <Save className="h-3.5 w-3.5" />
                      僅本地儲存
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  {order.birthday_plate && (
                    <div className="rounded-2xl border border-amber-300 border-l-4 border-l-amber-500 bg-amber-50 p-4">
                      <div className="text-xs font-bold text-amber-800 mb-1">🎂 生日牌內容</div>
                      <p className="text-base font-bold text-stone-900 whitespace-pre-wrap">
                        {order.birthday_plate}
                      </p>
                    </div>
                  )}
                  {order.customer_note && (
                    <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4">
                      <div className="text-xs font-bold text-stone-500 mb-1">備註</div>
                      <p className="text-sm text-stone-800 whitespace-pre-wrap">{order.customer_note}</p>
                    </div>
                  )}
                </>
              )}

              {/* Downstream Sync Preview (AppSheet Bridge) */}
              {canEditCs && (
                <details className="rounded-2xl border border-[#E7E1D8] bg-white p-4 text-xs">
                  <summary className="cursor-pointer font-semibold text-stone-500 hover:text-stone-800 select-none">
                    查看 AppSheet 同步預覽 (Zapiet Sync 11 欄)
                  </summary>
                  <div className="mt-3 rounded-xl bg-[#FAF8F5] p-3 border border-stone-100">
                    <div className="font-bold text-stone-700 flex items-center gap-1.5 mb-1">
                      <Sheet className="h-3.5 w-3.5 text-emerald-600" />
                      AppSheet 同步列 (Zapiet Sync)
                    </div>
                    <div className="font-mono text-[11px] text-stone-600 break-all">
                      {JSON.stringify(data.zapiet_sync_row_preview)}
                    </div>
                  </div>
                </details>
              )}
            </>
          )}
        </div>
      </aside>
    </div>
  )
}
