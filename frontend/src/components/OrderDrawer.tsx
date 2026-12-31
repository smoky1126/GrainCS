import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  AlertTriangle,
  Cake,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  Flame,
  Globe,
  History,
  Loader2,
  Mail,
  MapPin,
  MessageCircle,
  Mic,
  Paperclip,
  PencilLine,
  Phone,
  RotateCcw,
  Save,
  Send,
  Sheet,
  ShieldCheck,
  Store,
  User,
  X,
} from 'lucide-react'
import { api, shopBadgeClasses } from '../api'
import { useToast } from './ui'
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

type ContactTemplateKey = 'unpaid' | 'plate_fee' | 'general'

function normalizeWaDigits(rawPhone: string): string {
  const digits = (rawPhone || '').replace(/\D/g, '')
  if (!digits) return ''
  if (digits.length === 8) return `852${digits}`
  return digits
}

function buildContactTemplate(
  key: ContactTemplateKey,
  order: {
    order_name: string
    customer_name?: string
    pickup_date?: string
    time_slot?: string
    shop_label?: string
    birthday_plate?: string
  },
): { subject: string; body: string } {
  const greet = order.customer_name ? `${order.customer_name} 您好😊` : '您好😊'
  const when = [order.pickup_date, order.time_slot].filter(Boolean).join(' ')
  const where = order.shop_label || ''
  if (key === 'unpaid') {
    return {
      subject: `訂單 ${order.order_name} 付款確認提醒`,
      body:
        `${greet} 我們收到您的訂單 ${order.order_name}` +
        `${when ? `（${when}${where ? ` · ${where}` : ''}）` : ''}，` +
        `但系統顯示訂單尚未完成付款。如已透過 FPS / PayMe / 銀行轉帳付款，麻煩發送入數截圖給我們核對；如需重新付款，請告知我們為您跟進，謝謝🙏`,
    }
  }
  if (key === 'plate_fee') {
    return {
      subject: `訂單 ${order.order_name} 生日牌加購確認 (+HK$20)`,
      body:
        `${greet} 關於您的訂單 ${order.order_name}，我們見到您填寫了生日牌字句「${order.birthday_plate || ''}」，` +
        `但訂單內未包含朱古力生日牌項目（每塊 +HK$20）。請問您是否需要加購生日牌並補付 HK$20（可經 FPS / PayMe 入數），還是不需要生日牌呢？麻煩回覆我們確認，謝謝🙏`,
    }
  }
  return {
    subject: `訂單 ${order.order_name} 客服跟進`,
    body:
      `${greet} 關於您的訂單 ${order.order_name}` +
      `${when ? `（${when}${where ? ` · ${where}` : ''}）` : ''}，` +
      `想與您確認訂單安排，麻煩回覆我們，謝謝🙏`,
  }
}

export function OrderDrawer({ orderId, shops, userRole, onClose }: OrderDrawerProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const [pickupDate, setPickupDate] = useState('')
  const [timeSlot, setTimeSlot] = useState('')
  const [shopLabel, setShopLabel] = useState('')
  const [birthdayPlate, setBirthdayPlate] = useState('')
  const [customerNote, setCustomerNote] = useState('')
  const [paymentStatus, setPaymentStatus] = useState('PAID')
  const [fulfillmentStatus, setFulfillmentStatus] = useState('unfulfilled')
  const [internalNote, setInternalNote] = useState('')
  const [dispatchShop, setDispatchShop] = useState('')
  const [copiedSummary, setCopiedSummary] = useState(false)
  const [contactOpen, setContactOpen] = useState(false)
  const [contactKey, setContactKey] = useState<ContactTemplateKey>('general')
  const [contactSubject, setContactSubject] = useState('')
  const [contactBody, setContactBody] = useState('')
  const [historyOpen, setHistoryOpen] = useState(false)
  const [zoomMediaUrl, setZoomMediaUrl] = useState<string | null>(null)
  const [failedOrderMedia, setFailedOrderMedia] = useState<Record<string, boolean>>({})

  const canEditCs = userRole === 'admin' || userRole === 'cs'

  const { data, isLoading } = useQuery({
    queryKey: ['order-detail', orderId],
    queryFn: () => api.getOrderDetail(orderId!),
    enabled: Boolean(orderId),
  })

  const {
    data: historyData,
    isFetching: historyLoading,
    refetch: refetchHistory,
  } = useQuery({
    queryKey: ['order-history', orderId],
    queryFn: () => api.getOrderHistory(orderId!),
    enabled: Boolean(orderId && historyOpen),
  })

  useEffect(() => {
    if (!orderId) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [orderId, onClose])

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
      setCopiedSummary(false)
      const hasPlateBypass = (o.needs_check_reasons || '').includes('未加購牌')
      const isUnpaid = (o.payment_status || '').toUpperCase() === 'PENDING'
      const defaultKey: ContactTemplateKey = hasPlateBypass
        ? 'plate_fee'
        : isUnpaid
          ? 'unpaid'
          : 'general'
      setContactKey(defaultKey)
      setContactOpen(hasPlateBypass || isUnpaid)
      setHistoryOpen(false)
      const tpl = buildContactTemplate(defaultKey, o)
      setContactSubject(tpl.subject)
      setContactBody(tpl.body)
    }
  }, [data?.order])

  const contactEmailMut = useMutation({
    mutationFn: () =>
      api.contactOrderByEmail(orderId!, {
        subject: contactSubject,
        body_text: contactBody,
      }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['order-detail', orderId] })
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      toast.success(`已透過 Gmail 發送提醒至 ${res.to}，並記錄於 AI 統一收件箱`)
    },
    onError: (err) => {
      toast.error(`發送電郵失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const contactWaMut = useMutation({
    mutationFn: (mode: 'auto' | 'log_only') =>
      api.contactOrderByWhatsapp(orderId!, {
        body_text: contactBody,
        mode,
      }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['order-detail', orderId] })
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      if (res.sent_via === 'ycloud_api') {
        toast.success('已直接經 WhatsApp 發送訊息，並同步記錄至 AI 統一收件箱')
      } else if (res.sent_via === 'wa_me_fallback') {
        const waDigits = normalizeWaDigits(order?.customer_phone || '')
        if (waDigits) {
          window.open(`https://wa.me/${waDigits}?text=${encodeURIComponent(contactBody)}`, '_blank', 'noopener,noreferrer')
        }
        toast.info('已逾 24 小時 API 時限，已為您開啟 WhatsApp 預填訊息（送出後將自動同步至 AI 統一收件箱）')
      } else {
        toast.info('已開啟 WhatsApp 並標記聯絡紀錄（送出後將自動同步至 AI 統一收件箱）')
      }
    },
    onError: (err) => {
      toast.error(`WhatsApp 聯絡失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const patchMut = useMutation({
    mutationFn: (payload: Parameters<typeof api.patchOrder>[1]) => api.patchOrder(orderId!, payload),
    onSuccess: (res, vars) => {
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      qc.invalidateQueries({ queryKey: ['order-detail', orderId] })
      if (vars.clear_overrides) {
        toast.info('已解除人工鎖定，下次同步將跟隨 Shopify 資料')
      } else if (res.sheet_sync?.status === 'partial_working_file_only') {
        toast.info(res.sheet_sync.detail || `已更新 Working File 分店（第 ${res.sheet_sync.row} 列），但 Zapiet Sync 受保護未同步`)
      } else if (res.sheet_sync?.synced) {
        const shopifyNote = res.shopify_sync?.synced
          ? '及 Shopify'
          : res.shopify_sync?.status === 'missing_write_scope'
            ? '（Shopify 缺少 write_orders 權限未寫回）'
            : ''
        toast.success(`已儲存並同步至 AppSheet 試算表（第 ${res.sheet_sync.row} 列）${shopifyNote}`)
      } else if (res.sheet_sync?.status === 'sheet_protected' || res.sheet_sync?.status === 'error') {
        toast.error(res.sheet_sync.detail || '本地已儲存，但同步至 Google Sheet 失敗')
      } else if (res.sheet_sync?.status === 'pending_google_config') {
        toast.info('已儲存並鎖定修正（尚未連接 Google Service Account）')
      } else if (vars.kitchen_checked !== undefined && Object.keys(vars).length === 1) {
        toast.success(vars.kitchen_checked ? '已標記廚房備貨完成' : '已取消備貨標記')
      } else {
        toast.success('已儲存訂單變更')
      }
    },
    onError: (err) => {
      toast.error(`儲存失敗：${err instanceof Error ? err.message : String(err)}`)
    },
  })

  const resolveMut = useMutation({
    mutationFn: (decision: 'accept_shopify' | 'keep_cs') => api.resolveConflict(orderId!, decision),
    onSuccess: (res, decision) => {
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      qc.invalidateQueries({ queryKey: ['order-detail', orderId] })
      if (res.sheet_sync?.status === 'sheet_protected' || res.sheet_sync?.status === 'error') {
        toast.error(res.sheet_sync.detail || '衝突已處理，但同步 Google Sheet 失敗')
        return
      }
      toast.success(
        decision === 'accept_shopify'
          ? '已套用 Shopify 最新資料並解除該欄鎖定'
          : '已保留 CS 人工修正並忽略 Shopify 差異',
      )
    },
    onError: (err) => {
      toast.error(`處理衝突失敗：${err instanceof Error ? err.message : String(err)}`)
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

  const isDirty = Boolean(
    order &&
      (pickupDate !== (order.pickup_date || '') ||
        timeSlot !== (order.time_slot || '') ||
        shopLabel !== (order.shop_label || '') ||
        birthdayPlate !== (order.birthday_plate || '') ||
        customerNote !== (order.customer_note || '') ||
        paymentStatus !== (order.payment_status || 'PAID') ||
        fulfillmentStatus !== (order.fulfillment_status || 'unfulfilled') ||
        internalNote !== (order.internal_note || '') ||
        dispatchShop !== (order.dispatch_shop || '')),
  )

  const hasCustomerInfo = Boolean(
    order &&
      (order.customer_name || order.customer_phone || order.customer_email || order.delivery_address),
  )

  const copyText = (text: string, label: string) => {
    navigator.clipboard?.writeText(text)
    toast.success(`已複製${label}`)
  }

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
    setCopiedSummary(true)
    toast.success('已複製訂單摘要，可直接貼上 WhatsApp')
    window.setTimeout(() => setCopiedSummary(false), 1800)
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
      sync_to_shopify: syncToSheet,
    })
  }

  const switchContactTemplate = (nextKey: ContactTemplateKey) => {
    setContactKey(nextKey)
    if (order) {
      const tpl = buildContactTemplate(nextKey, order)
      setContactSubject(tpl.subject)
      setContactBody(tpl.body)
    }
  }

  const conflictEntries = order?.shopify_conflicts ? Object.entries(order.shopify_conflicts) : []

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-stone-950/35 backdrop-blur-[2px] animate-fade-in">
      <div className="fixed inset-0" onClick={onClose} />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={order ? `訂單 ${order.order_name}` : '訂單詳情'}
        className="relative z-10 flex h-full w-full max-w-xl flex-col bg-[#FAF8F5] shadow-2xl border-l border-[#E7E1D8] animate-slide-in-right"
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-3 border-b border-[#E7E1D8] bg-white px-5 py-4 shrink-0">
          <div className="flex items-center gap-2 flex-wrap min-w-0">
            <h2 className="text-lg sm:text-xl font-bold text-stone-900 tabular-nums">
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
              <span className="inline-flex items-center gap-1 rounded-full bg-orange-100 px-2 py-0.5 text-[11px] font-bold text-orange-800 tabular-nums">
                <Flame className="h-3 w-3" /> 大單 ({order.total_units})
              </span>
            )}
            {order?.has_manual_override && (
              <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 border border-sky-200 px-2 py-0.5 text-[11px] font-bold text-sky-700">
                <ShieldCheck className="h-3 w-3" /> CS 已鎖定
              </span>
            )}
            {(data?.linked_inbox_threads?.length ?? 0) > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-bold text-emerald-700">
                <MessageCircle className="h-3 w-3" /> 客人曾聯絡
              </span>
            )}
            {order?.order_channel === 'online_store' && (
              <span
                title="來源渠道：網店 (Online Store)"
                className="inline-flex items-center gap-1 rounded-full bg-stone-100 border border-stone-200/80 px-2 py-0.5 text-[11px] font-semibold text-stone-600"
              >
                <Globe className="h-3 w-3" /> 網店訂單
              </span>
            )}
            {order?.order_channel === 'draft_order' && (
              <span
                title={
                  order.created_by_staff
                    ? `來源渠道：草稿單（建立員工：${order.created_by_staff}）`
                    : '來源渠道：草稿單 (Shopify Draft Order)'
                }
                className="inline-flex items-center gap-1 rounded-full bg-violet-50 border border-violet-200 px-2 py-0.5 text-[11px] font-bold text-violet-700"
              >
                <PencilLine className="h-3 w-3" />
                {order.created_by_staff ? `草稿單 · ${order.created_by_staff}` : '草稿單'}
              </span>
            )}
            {order?.order_channel === 'pos' && (
              <span
                title={
                  order.created_by_staff
                    ? `來源渠道：門市 POS（建立員工：${order.created_by_staff}）`
                    : '來源渠道：門市 POS'
                }
                className="inline-flex items-center gap-1 rounded-full bg-teal-50 border border-teal-200 px-2 py-0.5 text-[11px] font-bold text-teal-700"
              >
                <Store className="h-3 w-3" />
                {order.created_by_staff ? `門市 POS · ${order.created_by_staff}` : '門市 POS'}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700 transition-colors shrink-0"
            aria-label="關閉 (Esc)"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {isLoading || !order ? (
            <div className="flex items-center justify-center py-20 text-stone-500 gap-2">
              <Loader2 className="h-5 w-5 animate-spin text-amber-700" />
              <span className="text-xs font-medium">正在讀取訂單詳情…</span>
            </div>
          ) : (
            <>
              {/* Side-by-Side Shopify Conflict Resolver (Trigger #4) */}
              {canEditCs && conflictEntries.length > 0 && (
                <div className="rounded-2xl border border-amber-300 bg-amber-50 p-4 space-y-3">
                  <div className="flex items-center gap-1.5 text-xs font-bold text-amber-950">
                    <AlertTriangle className="h-4 w-4 text-amber-700 shrink-0" />
                    偵測到 Shopify 更新了 CS 已鎖定的欄位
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
                      className="rounded-xl bg-amber-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50"
                    >
                      套用 Shopify 最新資料
                    </button>
                    <button
                      type="button"
                      disabled={resolveMut.isPending}
                      onClick={() => resolveMut.mutate('keep_cs')}
                      className="rounded-xl border border-amber-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100/60 disabled:opacity-50"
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
                    <div className="mt-0.5 leading-relaxed">{order.needs_check_reasons}</div>
                  </div>
                </div>
              )}

              {/* Linked WhatsApp / Gmail Customer Conversations (with inline photos & voice notes!) */}
              {data?.linked_inbox_threads && data.linked_inbox_threads.length > 0 && (
                <div className="rounded-2xl border border-emerald-200/90 bg-emerald-50/45 p-4 space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-950">
                      <MessageCircle className="h-4 w-4 text-emerald-700 shrink-0" />
                      客人曾於收件箱聯絡我們（請留意是否有額外要求／圖片／語音）
                    </div>
                    <Link
                      to={`/inbox?thread=${data.linked_inbox_threads[0].id}`}
                      onClick={onClose}
                      className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-800 hover:underline"
                    >
                      前往 AI 統一收件箱 <ExternalLink className="h-3 w-3" />
                    </Link>
                  </div>
                  <div className="space-y-2">
                    {data.linked_inbox_threads.map((th) => {
                      const chLabel =
                        th.channel === 'whatsapp'
                          ? 'WhatsApp'
                          : th.channel === 'gmail'
                            ? 'Gmail'
                            : th.channel === 'instagram'
                              ? 'IG DM'
                              : 'FB'
                      return (
                        <div
                          key={th.id}
                          className="rounded-xl border border-emerald-200/80 bg-white p-3 space-y-1.5"
                        >
                          <div className="flex items-center justify-between gap-2 text-[11px]">
                            <span className="inline-flex items-center gap-1.5 font-bold text-stone-800">
                              <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                                {chLabel}
                              </span>
                              <span>{th.customer_name}</span>
                              {(th.media_count ?? 0) > 0 && (
                                <span className="inline-flex items-center gap-0.5 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                                  <Paperclip className="h-2.5 w-2.5" />
                                  含 {th.media_count} 個附件
                                </span>
                              )}
                            </span>
                            <div className="flex items-center gap-2">
                              <span className="text-stone-400 tabular-nums">
                                {th.last_message_at.replace('T', ' ').slice(5, 16)}
                              </span>
                              <Link
                                to={`/inbox?thread=${th.id}`}
                                onClick={onClose}
                                className="text-[10.5px] font-semibold text-emerald-700 hover:underline"
                              >
                                開啟對話
                              </Link>
                            </div>
                          </div>
                          <div className="space-y-1.5 max-h-60 overflow-y-auto pr-1">
                            {th.messages.map((m) => (
                              <div
                                key={m.id}
                                className={`rounded-lg px-2.5 py-1.5 text-[11px] leading-relaxed space-y-1.5 ${
                                  m.direction === 'out'
                                    ? 'bg-amber-50/80 text-stone-700 ml-4'
                                    : 'bg-[#FAF8F5] text-stone-900 mr-4 font-medium'
                                }`}
                              >
                                <div>
                                  <span className="font-bold text-[10px] text-stone-500 mr-1.5">
                                    {m.direction === 'out' ? 'CS:' : '客人:'}
                                  </span>
                                  <span className="whitespace-pre-wrap break-words">
                                    {m.body_text.slice(0, 220)}
                                  </span>
                                </div>
                                {m.attachments && m.attachments.length > 0 && (
                                  <div className="space-y-1.5 pt-1">
                                    {m.attachments.map((att, idx) => {
                                      const mimeLower = (att.mime_type || '').toLowerCase()
                                      const fnameLower = (att.filename || '').toLowerCase()
                                      const isImg =
                                        mimeLower.startsWith('image/') ||
                                        /\.(jpg|jpeg|png|webp|gif|heic)$/.test(fnameLower)
                                      const isAudio =
                                        mimeLower.startsWith('audio/') ||
                                        /\.(ogg|opus|mp3|m4a|aac|wav|webm)$/.test(fnameLower) ||
                                        fnameLower.includes('audio')
                                      const isVideo =
                                        mimeLower.startsWith('video/') ||
                                        /\.(mp4|mov|3gp)$/.test(fnameLower)
                                      const mKey = `${m.id}-${idx}`
                                      const isExpired =
                                        Boolean(att.expired) || Boolean(failedOrderMedia[mKey])
                                      const mediaUrl = isExpired
                                        ? ''
                                        : att.message_id && att.attachment_id
                                          ? `/api/inbox/attachments/${encodeURIComponent(
                                              att.message_id,
                                            )}/${encodeURIComponent(
                                              att.attachment_id,
                                            )}?mime_type=${encodeURIComponent(att.mime_type)}`
                                          : att.cached_file
                                            ? `/api/inbox/media/${encodeURIComponent(att.cached_file)}`
                                            : att.url?.startsWith('/api/')
                                              ? att.url
                                              : att.url?.startsWith('http')
                                                ? `/api/inbox/messages/${m.id}/attachments/${idx}`
                                                : ''
                                      if (isExpired || !mediaUrl) {
                                        return (
                                          <div
                                            key={idx}
                                            className="rounded border border-stone-200 bg-stone-100 px-2 py-1 text-[10px] text-stone-500"
                                          >
                                            舊媒體已過期，請於 WhatsApp 手機查看
                                          </div>
                                        )
                                      }
                                      if (isImg) {
                                        return (
                                          <img
                                            key={idx}
                                            src={mediaUrl}
                                            alt={att.filename}
                                            loading="lazy"
                                            onClick={() => setZoomMediaUrl(mediaUrl)}
                                            onError={() =>
                                              setFailedOrderMedia((prev) => ({
                                                ...prev,
                                                [mKey]: true,
                                              }))
                                            }
                                            className="max-h-36 rounded-lg border border-[#E7E1D8] cursor-zoom-in object-contain bg-white"
                                          />
                                        )
                                      }
                                      if (isAudio) {
                                        return (
                                          <div key={idx} className="space-y-0.5">
                                            <div className="inline-flex items-center gap-1 text-[10px] text-emerald-800 font-semibold">
                                              <Mic className="h-3 w-3" /> 語音訊息
                                            </div>
                                            <audio
                                              controls
                                              preload="metadata"
                                              src={mediaUrl}
                                              onError={() =>
                                                setFailedOrderMedia((prev) => ({
                                                  ...prev,
                                                  [mKey]: true,
                                                }))
                                              }
                                              className="w-full h-8"
                                            />
                                          </div>
                                        )
                                      }
                                      if (isVideo) {
                                        return (
                                          <video
                                            key={idx}
                                            controls
                                            preload="metadata"
                                            src={mediaUrl}
                                            onError={() =>
                                              setFailedOrderMedia((prev) => ({
                                                ...prev,
                                                [mKey]: true,
                                              }))
                                            }
                                            className="max-h-40 w-full rounded-lg border border-[#E7E1D8] bg-black"
                                          />
                                        )
                                      }
                                      return (
                                        <a
                                          key={idx}
                                          href={mediaUrl}
                                          target="_blank"
                                          rel="noreferrer"
                                          className="inline-flex items-center gap-1 text-[10.5px] font-semibold text-amber-800 hover:underline"
                                        >
                                          <Paperclip className="h-3 w-3" />
                                          {att.filename}
                                          <ExternalLink className="h-2.5 w-2.5" />
                                        </a>
                                      )
                                    })}
                                  </div>
                                )}
                              </div>
                            ))}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}

              {/* Quick Actions Strip */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={patchMut.isPending}
                  onClick={() => patchMut.mutate({ kitchen_checked: !order.kitchen_checked })}
                  className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition-all ${
                    order.kitchen_checked
                      ? 'bg-emerald-600 text-white hover:bg-emerald-700 shadow-2xs'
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
                  {copiedSummary ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-emerald-600" />
                      已複製摘要
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      複製摘要
                    </>
                  )}
                </button>

                {data?.shopify_admin_url && canEditCs && (
                  <a
                    href={data.shopify_admin_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-700 hover:border-amber-400 hover:text-amber-800 transition-colors"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    在 Shopify 開啟
                  </a>
                )}

                {canEditCs && (order.customer_phone || order.customer_email) && (
                  <button
                    type="button"
                    onClick={() => setContactOpen((v) => !v)}
                    className={`inline-flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-xs font-semibold transition-colors ${
                      contactOpen
                        ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                        : 'border-[#E7E1D8] bg-white text-stone-700 hover:border-emerald-400 hover:text-emerald-700'
                    }`}
                  >
                    <MessageCircle className="h-3.5 w-3.5" />
                    聯絡客人
                  </button>
                )}
              </div>

              {/* Quick 1-Click Customer Contact (Unpaid Reminder / +$20 Plate Top-Up / General) */}
              {canEditCs && contactOpen && (order.customer_phone || order.customer_email) && (
                <div className="rounded-2xl border border-emerald-200 bg-emerald-50/40 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-950">
                      <MessageCircle className="h-4 w-4 text-emerald-700" />
                      快速聯絡客人（WhatsApp / Gmail）
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {(
                        [
                          { k: 'unpaid', label: '催款提醒' },
                          { k: 'plate_fee', label: '生日牌補費 (+$20)' },
                          { k: 'general', label: '一般聯絡' },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.k}
                          type="button"
                          onClick={() => switchContactTemplate(opt.k)}
                          className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                            contactKey === opt.k
                              ? 'bg-emerald-700 text-white'
                              : 'bg-white border border-emerald-200 text-emerald-900 hover:bg-emerald-100/60'
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <textarea
                    rows={3}
                    value={contactBody}
                    onChange={(e) => setContactBody(e.target.value)}
                    className="w-full rounded-xl border border-emerald-200 bg-white px-3 py-2 text-xs text-stone-800 leading-relaxed focus:border-emerald-500 focus:outline-none"
                  />

                  <div className="flex flex-wrap items-center gap-2">
                    {normalizeWaDigits(order.customer_phone || '') &&
                      (data?.whatsapp_direct_ready ? (
                        <button
                          type="button"
                          disabled={contactWaMut.isPending || !contactBody.trim()}
                          onClick={() => contactWaMut.mutate('auto')}
                          title="此客人 24 小時內曾發 WhatsApp 訊息，可直接經 YCloud 發送並記錄於 AI 統一收件箱"
                          className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50 transition-colors"
                        >
                          {contactWaMut.isPending ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Send className="h-3.5 w-3.5" />
                          )}
                          直接經 WhatsApp 發送
                        </button>
                      ) : (
                        <a
                          href={`https://wa.me/${normalizeWaDigits(order.customer_phone || '')}?text=${encodeURIComponent(contactBody)}`}
                          target="_blank"
                          rel="noreferrer"
                          onClick={() => contactWaMut.mutate('log_only')}
                          title="開啟 WhatsApp 預填訊息，發送後 YCloud 會自動同步到 AI 統一收件箱"
                          className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700 transition-colors"
                        >
                          <MessageCircle className="h-3.5 w-3.5" />
                          WhatsApp 聯絡
                        </a>
                      ))}
                    {order.customer_email && (
                      <button
                        type="button"
                        disabled={contactEmailMut.isPending || !contactBody.trim()}
                        onClick={() => contactEmailMut.mutate()}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50 transition-colors"
                      >
                        {contactEmailMut.isPending ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Send className="h-3.5 w-3.5" />
                        )}
                        直接發送 Gmail
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => copyText(contactBody, '聯絡訊息')}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-emerald-50 transition-colors"
                    >
                      <Copy className="h-3.5 w-3.5" />
                      複製訊息
                    </button>
                  </div>

                  {data?.contact_history && data.contact_history.length > 0 && (
                    <div className="border-t border-emerald-200/70 pt-2 space-y-1">
                      <div className="text-[11px] font-bold text-emerald-900">
                        已聯絡紀錄（避免同事重複提醒）
                      </div>
                      {data.contact_history.slice(0, 3).map((ch, idx) => (
                        <div
                          key={`${ch.created_at}-${idx}`}
                          className="flex items-center justify-between gap-2 text-[11px] text-emerald-900/80"
                        >
                          <span className="truncate">
                            {ch.channel === 'gmail' ? 'Gmail' : 'WhatsApp'} · {ch.actor_email.split('@')[0]}
                            {ch.preview ? `：${ch.preview}` : ''}
                          </span>
                          <span className="shrink-0 tabular-nums text-emerald-800/70">
                            {ch.created_at.replace('T', ' ').slice(5, 16)}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Customer & Delivery Contact Card */}
              {hasCustomerInfo && (
                <div className="rounded-2xl border border-[#E7E1D8] bg-white px-4 py-3 text-xs space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                      {order.customer_name && (
                        <span className="inline-flex items-center gap-1.5 font-semibold text-stone-900">
                          <User className="h-3.5 w-3.5 text-stone-400" />
                          {order.customer_name}
                        </span>
                      )}
                      {order.customer_phone && (
                        <span className="inline-flex items-center gap-1.5">
                          <Phone className="h-3.5 w-3.5 text-stone-400" />
                          <a
                            href={`tel:${order.customer_phone.replace(/\s+/g, '')}`}
                            className="font-semibold text-amber-800 hover:underline tabular-nums"
                          >
                            {order.customer_phone}
                          </a>
                          <button
                            type="button"
                            onClick={() => copyText(order.customer_phone, '客人電話')}
                            className="rounded p-0.5 text-stone-400 hover:bg-[#FAF8F5] hover:text-stone-700"
                            title="複製電話"
                          >
                            <Copy className="h-3 w-3" />
                          </button>
                        </span>
                      )}
                      {order.customer_email && (
                        <span className="inline-flex items-center gap-1.5 text-stone-500">
                          <Mail className="h-3.5 w-3.5 text-stone-400" />
                          <span className="truncate max-w-[200px]">{order.customer_email}</span>
                        </span>
                      )}
                    </div>
                  </div>
                  {order.delivery_address && (
                    <div className="flex items-start justify-between gap-2 border-t border-[#E7E1D8]/60 pt-2 text-stone-600">
                      <span className="inline-flex items-start gap-1.5 leading-relaxed">
                        <MapPin className="h-3.5 w-3.5 text-amber-700 shrink-0 mt-0.5" />
                        <span>{order.delivery_address}</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => copyText(order.delivery_address, '送貨地址')}
                        className="shrink-0 inline-flex items-center gap-1 rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2 py-0.5 text-[11px] font-medium text-stone-600 hover:text-stone-900"
                      >
                        <Copy className="h-3 w-3" /> 複製地址
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* Line Items Table */}
              <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden">
                <div className="border-b border-[#E7E1D8]/80 bg-[#FAF8F5] px-4 py-2.5 flex items-center justify-between">
                  <span className="text-xs font-bold text-stone-700">訂購項目明細</span>
                  <span className="text-xs font-semibold text-stone-500 tabular-nums">
                    {order.item_count} 款 · 共 {order.total_units} 件
                  </span>
                </div>
                <table className="w-full text-sm">
                  <tbody className="divide-y divide-[#E7E1D8]/60">
                    {data.items.map((it) => (
                      <tr key={it.id} className="hover:bg-[#FAF8F5]/60">
                        <td className="px-4 py-2.5 font-mono text-xs text-stone-400 w-20">
                          {it.sku || '—'}
                        </td>
                        <td className="px-2 py-2.5">
                          <div className="text-[13px] font-semibold text-stone-900">
                            {it.title_zh || it.title_en}
                          </div>
                          {it.title_en && it.title_en !== it.title_zh && (
                            <div className="text-[11px] text-stone-400">{it.title_en}</div>
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-right whitespace-nowrap">
                          <span className="inline-flex rounded-lg bg-[#FAF8F5] border border-[#E7E1D8] px-2 py-0.5 text-xs font-bold text-stone-900 tabular-nums">
                            × {it.quantity}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* CS Direct Correction Form */}
              {canEditCs ? (
                <div className="rounded-2xl border border-[#E7E1D8] bg-white p-4 space-y-3.5 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-bold text-stone-900 flex items-center gap-1.5">
                        <PencilLine className="h-4 w-4 text-amber-700" />
                        核對與修正訂單資料
                      </h3>
                      <p className="text-[11px] text-stone-400 mt-0.5">
                        修改後會自動鎖定，避免被 Shopify 自動同步覆蓋；可一鍵同步至 AppSheet 試算表
                      </p>
                    </div>
                    {order.has_manual_override && (
                      <button
                        type="button"
                        disabled={patchMut.isPending}
                        onClick={() => patchMut.mutate({ clear_overrides: true })}
                        className="inline-flex items-center gap-1 rounded-lg border border-[#E7E1D8] px-2 py-1 text-[11px] font-semibold text-stone-500 hover:text-stone-800 hover:bg-[#FAF8F5] shrink-0"
                        title="解除人工鎖定，允許下次 Shopify 同步重新覆蓋"
                      >
                        <RotateCcw className="h-3 w-3" /> 解除鎖定
                      </button>
                    )}
                  </div>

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
                        時段（選填）
                      </label>
                      <input
                        type="text"
                        value={timeSlot}
                        onChange={(e) => setTimeSlot(e.target.value)}
                        placeholder="例：13:30-14:30"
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
                        <option value="PAID">已付款 (PAID)</option>
                        <option value="PENDING">未付款 (PENDING)</option>
                        <option value="REFUNDED">已退款 (REFUNDED)</option>
                      </select>
                    </div>

                    <div>
                      <label className="block text-[11px] font-semibold text-stone-500 mb-1">
                        出貨 / 暫緩狀態
                      </label>
                      <select
                        value={fulfillmentStatus}
                        onChange={(e) => setFulfillmentStatus(e.target.value)}
                        className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm font-medium text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                      >
                        <option value="unfulfilled">待取貨 / 待送貨</option>
                        <option value="fulfilled">已完成</option>
                        <option value="On Hold">暫緩生產 (On Hold)</option>
                      </select>
                    </div>
                  </div>

                  <div>
                    <label className="inline-flex items-center gap-1 text-[11px] font-semibold text-amber-800 mb-1">
                      <Cake className="h-3.5 w-3.5" />
                      生日牌內容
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
                      訂單備註（顯示於廚房及 AppSheet 卡片）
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
                      CS 內部備註（只供客服內部查閱，例如 Lalamove 報價）
                    </label>
                    <input
                      type="text"
                      value={internalNote}
                      onChange={(e) => setInternalNote(e.target.value)}
                      placeholder="例：Lalamove $85 · 客人已確認改時間"
                      className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm text-stone-800 focus:border-amber-500 focus:bg-white focus:outline-none"
                    />
                  </div>
                </div>
              ) : (
                <>
                  {order.birthday_plate && (
                    <div className="rounded-2xl border border-amber-300 border-l-4 border-l-amber-600 bg-amber-50 p-4">
                      <div className="inline-flex items-center gap-1.5 text-xs font-bold text-amber-800 mb-1">
                        <Cake className="h-3.5 w-3.5" />
                        生日牌內容
                      </div>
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

              {/* Collapsible Order Change History (GrainCS + Google Sheet + Shopify / Zapiet) */}
              <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden text-xs">
                <button
                  type="button"
                  onClick={() => setHistoryOpen((v) => !v)}
                  className="w-full flex items-center justify-between gap-2 px-4 py-3 font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
                >
                  <span className="inline-flex items-center gap-1.5">
                    <History className="h-3.5 w-3.5 text-amber-700" />
                    訂單變更紀錄（GrainCS / Google Sheet / Shopify · Zapiet）
                  </span>
                  <span className="text-[11px] text-stone-400">
                    {historyOpen ? '收起' : '展開查看'}
                  </span>
                </button>

                {historyOpen && (
                  <div className="border-t border-[#E7E1D8]/70 px-4 py-3 space-y-2.5 bg-[#FAF8F5]/50">
                    <div className="flex items-center justify-between text-[11px] text-stone-500">
                      <span>顯示同事修正、試算表修改及 Shopify / Zapiet 時間軸</span>
                      <button
                        type="button"
                        disabled={historyLoading}
                        onClick={() => refetchHistory()}
                        className="font-semibold text-amber-800 hover:underline disabled:opacity-50"
                      >
                        {historyLoading ? '讀取中…' : '重新整理'}
                      </button>
                    </div>

                    {historyLoading && !historyData ? (
                      <div className="flex items-center gap-2 py-4 text-stone-400">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-amber-700" />
                        正在讀取訂單變更紀錄…
                      </div>
                    ) : !historyData?.entries?.length ? (
                      <div className="rounded-xl bg-white border border-[#E7E1D8] px-3 py-3 text-stone-400 text-center">
                        暫無變更紀錄
                      </div>
                    ) : (
                      <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                        {historyData.entries.map((ev) => {
                          const badge =
                            ev.source === 'graincs'
                              ? { label: 'GrainCS', cls: 'bg-amber-100 text-amber-900' }
                              : ev.source === 'sheet'
                                ? { label: 'Google Sheet', cls: 'bg-sky-100 text-sky-800' }
                                : ev.source === 'zapiet'
                                  ? { label: 'Zapiet', cls: 'bg-violet-100 text-violet-800' }
                                  : { label: 'Shopify', cls: 'bg-emerald-100 text-emerald-800' }
                          let hkTime = ev.created_at.replace('T', ' ').slice(5, 16)
                          try {
                            const dt = new Date(ev.created_at)
                            if (!Number.isNaN(dt.getTime())) {
                              hkTime = new Intl.DateTimeFormat('zh-HK', {
                                timeZone: 'Asia/Hong_Kong',
                                month: '2-digit',
                                day: '2-digit',
                                hour: '2-digit',
                                minute: '2-digit',
                                hour12: false,
                              }).format(dt)
                            }
                          } catch {
                            // fallback above
                          }
                          return (
                            <div
                              key={ev.id}
                              className="rounded-xl border border-[#E7E1D8] bg-white p-2.5 space-y-1"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-1.5">
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  <span className={`rounded-md px-1.5 py-0.5 text-[10px] font-bold ${badge.cls}`}>
                                    {badge.label}
                                  </span>
                                  <span className="font-bold text-stone-900">{ev.actor}</span>
                                </div>
                                <span className="text-[10px] text-stone-400 tabular-nums">{hkTime}</span>
                              </div>
                              <div className="text-[11px] text-stone-700 leading-relaxed">
                                {ev.summary}
                              </div>
                              {ev.changes.length > 0 && (
                                <div className="mt-1 space-y-0.5 border-t border-stone-100 pt-1 text-[11px]">
                                  {ev.changes.map((c, idx) => (
                                    <div key={`${c.field}-${idx}`} className="text-stone-600 break-words">
                                      <span className="font-semibold text-stone-500">{c.label}：</span>
                                      <span className="line-through text-stone-400 mr-1">
                                        {c.before || '（空）'}
                                      </span>
                                      <span className="text-stone-400 mr-1">→</span>
                                      <span className="font-bold text-stone-900">
                                        {c.after || '（空）'}
                                      </span>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Collapsed Technical Sync Preview */}
              {canEditCs && (
                <details className="rounded-2xl border border-[#E7E1D8] bg-white px-4 py-3 text-xs">
                  <summary className="cursor-pointer font-semibold text-stone-500 hover:text-stone-800 select-none">
                    進階：檢視試算表同步欄位
                  </summary>
                  <div className="mt-3 rounded-xl bg-[#FAF8F5] p-3 border border-[#E7E1D8]/70">
                    <div className="font-semibold text-stone-700 flex items-center gap-1.5 mb-1">
                      <Sheet className="h-3.5 w-3.5 text-emerald-600" />
                      同步資料預覽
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

        {/* Sticky Footer Save Bar for CS/Admin */}
        {canEditCs && order && (
          <div className="border-t border-[#E7E1D8] bg-white px-5 py-3.5 shrink-0 flex flex-wrap items-center justify-between gap-2 shadow-[0_-4px_16px_rgba(28,25,23,0.04)]">
            <div className="text-[11px] font-medium">
              {isDirty ? (
                <span className="inline-flex items-center gap-1.5 text-amber-800 font-semibold">
                  <span className="h-2 w-2 rounded-full bg-amber-600" />
                  尚有未儲存修改
                </span>
              ) : order.sheet_synced_at ? (
                <span className="text-stone-400 tabular-nums">
                  已同步 Sheet · {order.sheet_synced_at.replace('T', ' ').slice(5, 16)}
                </span>
              ) : (
                <span className="text-stone-400">按 Esc 可關閉視窗</span>
              )}
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={patchMut.isPending}
                onClick={() => handleSaveCorrection(false)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-50 transition-colors"
              >
                <Save className="h-3.5 w-3.5" />
                僅本地儲存
              </button>
              <button
                type="button"
                disabled={patchMut.isPending}
                onClick={() => handleSaveCorrection(true)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white shadow-xs hover:bg-amber-800 disabled:opacity-50 transition-colors"
              >
                {patchMut.isPending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Sheet className="h-3.5 w-3.5" />
                )}
                儲存並同步 Sheet & Shopify
              </button>
            </div>
          </div>
        )}
      </aside>
      {zoomMediaUrl && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-black/80 p-4"
          onClick={() => setZoomMediaUrl(null)}
        >
          <button
            type="button"
            onClick={() => setZoomMediaUrl(null)}
            className="absolute top-4 right-4 rounded-full bg-white/15 p-2 text-white hover:bg-white/25"
            aria-label="關閉預覽"
          >
            <X className="h-5 w-5" />
          </button>
          <img
            src={zoomMediaUrl}
            alt="附件預覽"
            onClick={(e) => e.stopPropagation()}
            className="max-h-[90vh] max-w-[92vw] rounded-xl object-contain shadow-2xl bg-white"
          />
        </div>
      )}
    </div>
  )
}
