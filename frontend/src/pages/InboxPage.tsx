import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  CheckCircle2,
  Copy,
  CreditCard,
  ExternalLink,
  Inbox as InboxIcon,
  Mail,
  MessageCircle,
  Package,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShoppingBag,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api'
import type { InboxAttachment, InboxThread, OrderRecord } from '../types'

interface InboxPageProps {
  onSelectOrder: (order: OrderRecord) => void
}

const CHANNEL_BADGE: Record<string, { label: string; cls: string }> = {
  gmail: { label: 'Gmail', cls: 'bg-rose-50 text-rose-700 border-rose-200' },
  whatsapp: { label: 'WhatsApp', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  instagram: { label: 'IG DM', cls: 'bg-fuchsia-50 text-fuchsia-700 border-fuchsia-200' },
  messenger: { label: 'FB', cls: 'bg-sky-50 text-sky-700 border-sky-200' },
}

const TONE_BUTTONS = [
  { id: 'standard', label: '✨ 標準草稿' },
  { id: 'warmer', label: '💛 更親切' },
  { id: 'shorter', label: '⚡ 更簡短' },
  { id: 'english', label: '🇬🇧 英文' },
  { id: 'with_addresses', label: '📍 附分店資料' },
  { id: 'payment_confirmed', label: '✅ 確認入數' },
]

export function InboxPage({ onSelectOrder }: InboxPageProps) {
  const qc = useQueryClient()
  const [channelFilter, setChannelFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState('open')
  const [proofOnly, setProofOnly] = useState(false)
  const [searchQ, setSearchQ] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)

  // Reply composer
  const [replyText, setReplyText] = useState('')
  const [aiExtraNote, setAiExtraNote] = useState('')
  const [aiUsed, setAiUsed] = useState(false)
  const [resolveAfterSend, setResolveAfterSend] = useState(false)
  const [saveAsStyle, setSaveAsStyle] = useState(false)
  const [aiBanner, setAiBanner] = useState('')
  const [toast, setToast] = useState<string>('')

  // Modals / Drawers
  const [scratchOpen, setScratchOpen] = useState(false)
  const [kbOpen, setKbOpen] = useState(false)
  const [kbTab, setKbTab] = useState<'kb' | 'products' | 'style'>('kb')
  const [manualOpen, setManualOpen] = useState(false)
  const [zoomImgUrl, setZoomImgUrl] = useState<string | null>(null)
  const [proofAnalysis, setProofAnalysis] = useState<Record<string, unknown> | null>(null)

  // Scratchpad state
  const [spText, setSpText] = useState('')
  const [spPhone, setSpPhone] = useState('')
  const [spTone, setSpTone] = useState('standard')
  const [spExtraNote, setSpExtraNote] = useState('')
  const [spDraft, setSpDraft] = useState('')
  const [spOrders, setSpOrders] = useState<
    { order_name: string; pickup_date: string; shop_label: string; payment_status: string }[]
  >([])

  // Manual inquiry form
  const [mChannel, setMChannel] = useState('whatsapp')
  const [mName, setMName] = useState('')
  const [mPhone, setMPhone] = useState('')
  const [mEmail, setMEmail] = useState('')
  const [mBody, setMBody] = useState('')

  // KB editor state
  const [kbSearch, setKbSearch] = useState('')
  const [kbTitle, setKbTitle] = useState('')
  const [kbCat, setKbCat] = useState('常見問題')
  const [kbZh, setKbZh] = useState('')
  const [kbEn, setKbEn] = useState('')
  const [prodSearch, setProdSearch] = useState('')
  const [styleReply, setStyleReply] = useState('')
  const [styleStaff, setStyleStaff] = useState('')

  const { data: meta } = useQuery({
    queryKey: ['inbox-meta'],
    queryFn: api.getInboxMeta,
  })

  const { data: listData, isLoading: listLoading } = useQuery({
    queryKey: ['inbox-threads', channelFilter, statusFilter, proofOnly, searchQ],
    queryFn: () =>
      api.listInboxThreads({
        channel: channelFilter,
        status: statusFilter,
        paymentProofOnly: proofOnly,
        q: searchQ,
      }),
  })

  const activeThreadId = selectedId ?? listData?.threads[0]?.id ?? null

  const { data: detail, isFetching: detailFetching } = useQuery({
    queryKey: ['inbox-thread', activeThreadId],
    queryFn: () => api.getInboxThread(activeThreadId!),
    enabled: Boolean(activeThreadId),
  })

  const { data: kbData } = useQuery({
    queryKey: ['inbox-kb', kbSearch],
    queryFn: () => api.listKbEntries(kbSearch),
    enabled: kbOpen || Boolean(activeThreadId),
  })

  const { data: prodData } = useQuery({
    queryKey: ['inbox-products', prodSearch],
    queryFn: () => api.listShopifyProducts(prodSearch),
    enabled: kbOpen && kbTab === 'products',
  })

  const { data: styleData } = useQuery({
    queryKey: ['inbox-styles'],
    queryFn: api.listStyleSamples,
    enabled: kbOpen && kbTab === 'style',
  })

  const notify = (msg: string) => {
    setToast(msg)
    setTimeout(() => setToast(''), 4000)
  }

  const syncGmailMut = useMutation({
    mutationFn: api.syncGmailInbox,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify(
        res.status === 'ok'
          ? `Gmail 同步完成：新增 ${res.synced} 封客人查詢（已自動過濾 ${res.skipped_junk ?? 0} 封廣告/系統郵件）`
          : res.detail || '尚未連線 Gmail 帳號',
      )
    },
  })

  const disconnectGmailMut = useMutation({
    mutationFn: api.disconnectGmail,
    onSuccess: (res) => {
      setSelectedId(null)
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify(`已中斷 Gmail 連線並清除 ${res.cleared_threads} 封舊郵件，現在可切換連線正確的 CS 帳號！`)
    },
  })

  const replyMut = useMutation({
    mutationFn: () =>
      api.replyInboxThread(activeThreadId!, {
        body_text: replyText,
        ai_draft_used: aiUsed,
        resolve_thread: resolveAfterSend,
        save_as_style_sample: saveAsStyle,
      }),
    onSuccess: (res) => {
      setReplyText('')
      setAiUsed(false)
      setSaveAsStyle(false)
      setAiBanner('')
      qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify(
        res.delivered_via === 'local_record'
          ? '已儲存回覆紀錄（尚未連接此渠道發送 API，可先複製貼上發送）'
          : `已成功透過 ${res.delivered_via.replace('_ycloud', '').toUpperCase()} 傳送回覆！`,
      )
    },
  })

  const aiDraftMut = useMutation({
    mutationFn: (tone: string) =>
      api.generateThreadAiDraft(activeThreadId!, { tone, extra_note: aiExtraNote }),
    onSuccess: (res) => {
      setReplyText(res.draft)
      setAiUsed(true)
      setAiBanner(
        res.warning ||
          `由 ${res.engine} 生成（參考 ${res.context_used.kb_count} 條知識庫、${res.context_used.product_count} 項產品、${res.context_used.order_count} 張訂單）`,
      )
    },
  })

  const patchThreadMut = useMutation({
    mutationFn: (payload: { status?: string; is_payment_proof?: boolean }) =>
      api.patchInboxThread(activeThreadId!, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
    },
  })

  const confirmPayMut = useMutation({
    mutationFn: (orderId: string) => api.confirmPaymentProof(activeThreadId!, orderId),
    onSuccess: (res) => {
      setReplyText(res.confirmation_draft)
      setAiUsed(true)
      setAiBanner(`已將訂單 ${res.order.order_name} 標記為 PAID 並生成入數確認回覆，請核對後按傳送！`)
      qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })

  const scratchMut = useMutation({
    mutationFn: () =>
      api.generateScratchpadDraft({
        customer_text: spText,
        customer_phone: spPhone,
        tone: spTone,
        channel: 'whatsapp',
        extra_note: spExtraNote,
      }),
    onSuccess: (res) => {
      setSpDraft(res.draft)
      setSpOrders(res.matched_orders || [])
    },
  })

  const manualMut = useMutation({
    mutationFn: () =>
      api.createManualThread({
        channel: mChannel,
        customer_name: mName,
        customer_phone: mPhone,
        customer_email: mEmail,
        body_text: mBody,
      }),
    onSuccess: (res) => {
      setManualOpen(false)
      setMName('')
      setMPhone('')
      setMEmail('')
      setMBody('')
      setSelectedId(res.thread_id)
      setStatusFilter('open')
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      notify('已新增客人查詢對話')
    },
  })

  const syncKbMut = useMutation({
    mutationFn: api.syncKbSheet,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-kb'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify(`已同步 CS Quick Reply 試算表：共 ${res.synced} 條範本`)
    },
    onError: (err) => notify(err instanceof Error ? err.message : String(err)),
  })

  const syncProdMut = useMutation({
    mutationFn: api.syncShopifyProducts,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-products'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify(`已同步 Shopify 產品目錄：共 ${res.synced} 項產品`)
    },
    onError: (err) => notify(err instanceof Error ? err.message : String(err)),
  })

  const saveKbMut = useMutation({
    mutationFn: () =>
      api.saveKbEntry({
        category: kbCat,
        title: kbTitle,
        content_zh: kbZh,
        content_en: kbEn,
      }),
    onSuccess: () => {
      setKbTitle('')
      setKbZh('')
      setKbEn('')
      qc.invalidateQueries({ queryKey: ['inbox-kb'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify('已新增知識庫條目')
    },
  })

  const delKbMut = useMutation({
    mutationFn: api.deleteKbEntry,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inbox-kb'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
    },
  })

  const addStyleMut = useMutation({
    mutationFn: () =>
      api.addStyleSample({
        staff_reply: styleReply,
        staff_name: styleStaff || 'CS',
      }),
    onSuccess: () => {
      setStyleReply('')
      setStyleStaff('')
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify('已新增客服語氣範本')
    },
  })

  const learnStyleMut = useMutation({
    mutationFn: api.learnGmailStyle,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify(`已從 Gmail 已寄出郵件學習 ${res.learned} 條真實語氣範本`)
    },
  })

  const importMboxMut = useMutation({
    mutationFn: api.importStyleMbox,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      notify(`已從 Google Groups 匯出檔（掃描 ${res.scanned} 封）學習 ${res.imported} 條真實客服回覆！`)
    },
    onError: (err) => notify(`匯入 .mbox 失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const handleConnectGmail = async () => {
    try {
      const { auth_url } = await api.getGmailAuthUrl()
      window.location.href = auth_url
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err))
    }
  }

  const handleAnalyzeAttachment = async (att: InboxAttachment) => {
    if (!att.message_id || !att.attachment_id) return
    try {
      const res = await api.analyzePaymentProofAttachment(att.message_id, att.attachment_id, att.mime_type)
      if (res.analyzed && res.result) {
        setProofAnalysis(res.result)
      } else {
        notify(res.detail || '無法解析此入數截圖')
      }
    } catch (err) {
      notify(`解析入數截圖失敗：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const copyToClipboard = (text: string) => {
    navigator.clipboard.writeText(text)
    notify('已複製回覆文字，可直接貼上 WhatsApp / IG！')
  }

  const activeThread: InboxThread | undefined = detail?.thread

  return (
    <div className="space-y-4">
      {/* Top Toolbar */}
      <div className="rounded-3xl border border-[#E7E1D8] bg-white px-5 py-4 shadow-[0_2px_10px_rgba(28,25,23,0.03)] flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold text-stone-900 flex items-center gap-2">
              <InboxIcon className="h-5 w-5 text-amber-700" />
              全渠道 AI 統一收件箱
            </h1>
            <span className="rounded-full bg-amber-50 border border-amber-200 px-2.5 py-0.5 text-[11px] font-bold text-amber-900">
              {meta?.ai.gemini_ready ? `${meta.ai.gemini_model} AI 已連線` : '本地快捷範本模式'}
            </span>
            <span
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                meta?.channels.whatsapp_connected
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : 'bg-stone-50 border-stone-200 text-stone-500'
              }`}
            >
              WhatsApp {meta?.channels.whatsapp_connected ? '已連線' : '待連線'}
            </span>
            <span
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                meta?.channels.gmail_connected
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : 'bg-stone-50 border-stone-200 text-stone-500'
              }`}
            >
              Gmail {meta?.channels.gmail_connected ? '已連線' : '待連線'}
            </span>
          </div>
          <p className="text-xs text-stone-500 mt-1">
            集中處理 cs@ / hello@ 電郵（自動解析 Shopify 查詢表單與入數證明）、IG DM、FB 與 WhatsApp，右側即時顯示客人訂單。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {meta?.channels.gmail_connected ? (
            <>
              <button
                type="button"
                disabled={syncGmailMut.isPending}
                onClick={() => syncGmailMut.mutate()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${syncGmailMut.isPending ? 'animate-spin text-amber-600' : ''}`} />
                同步郵件
              </button>
              <button
                type="button"
                disabled={disconnectGmailMut.isPending}
                onClick={() => {
                  if (window.confirm('確定切換 Gmail 帳號並清除已同步的舊郵件？')) {
                    disconnectGmailMut.mutate()
                  }
                }}
                className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-2 text-xs font-semibold text-stone-500 hover:text-rose-700 hover:border-rose-200"
              >
                切換帳號
              </button>
            </>
          ) : meta?.channels.gmail_oauth_ready ? (
            <button
              type="button"
              onClick={handleConnectGmail}
              className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-bold text-rose-800 hover:bg-rose-100"
            >
              <Mail className="h-3.5 w-3.5" />
              連線 Gmail
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => setManualOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
          >
            <Plus className="h-3.5 w-3.5" />
            記錄查詢
          </button>

          <button
            type="button"
            onClick={() => setKbOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
          >
            <BookOpen className="h-3.5 w-3.5 text-amber-700" />
            知識庫 & 產品 ({(meta?.counts.kb_entries ?? 0) + (meta?.counts.shopify_products ?? 0)})
          </button>

          <button
            type="button"
            onClick={() => setScratchOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-bold text-white hover:bg-amber-800 shadow-xs"
          >
            <Sparkles className="h-3.5 w-3.5" />
            快速 AI 草稿 (WhatsApp)
          </button>
        </div>
      </div>

      {toast && (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-semibold text-emerald-900 flex items-center justify-between">
          <span>{toast}</span>
          <button type="button" onClick={() => setToast('')}>
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* 3-Pane Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 min-h-[640px]">
        {/* LEFT PANE: Thread List */}
        <div className="lg:col-span-3 rounded-3xl border border-[#E7E1D8] bg-white flex flex-col overflow-hidden">
          <div className="p-3 border-b border-[#E7E1D8] space-y-2.5 bg-[#FAF8F5]/60">
            <div className="relative">
              <Search className="h-3.5 w-3.5 text-stone-400 absolute left-3 top-2.5" />
              <input
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
                placeholder="搜尋客人、電話、電郵、主旨…"
                className="w-full rounded-xl border border-[#E7E1D8] bg-white pl-8 pr-3 py-1.5 text-xs text-stone-800 focus:outline-none focus:border-amber-500"
              />
            </div>

            <div className="flex flex-wrap gap-1">
              {[
                { id: 'open', label: `未回覆 (${listData?.counts.open ?? 0})` },
                { id: 'pending', label: `跟進中 (${listData?.counts.pending ?? 0})` },
                { id: 'resolved', label: '已解決' },
                { id: 'all', label: '全部' },
              ].map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => setStatusFilter(s.id)}
                  className={`rounded-lg px-2 py-1 text-[11px] font-semibold ${
                    statusFilter === s.id
                      ? 'bg-stone-900 text-white'
                      : 'bg-white border border-[#E7E1D8] text-stone-600 hover:bg-stone-50'
                  }`}
                >
                  {s.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-1">
              {['all', 'whatsapp', 'gmail', 'instagram', 'messenger'].map((ch) => (
                <button
                  key={ch}
                  type="button"
                  onClick={() => setChannelFilter(ch)}
                  className={`rounded-md px-2 py-0.5 text-[10px] font-bold ${
                    channelFilter === ch
                      ? 'bg-[#F3ECE1] text-stone-900'
                      : 'text-stone-500 hover:bg-stone-100'
                  }`}
                >
                  {ch === 'all' ? '全渠道' : CHANNEL_BADGE[ch]?.label || ch}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setProofOnly((v) => !v)}
                className={`ml-auto inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-bold ${
                  proofOnly
                    ? 'border-amber-500 bg-amber-100 text-amber-950'
                    : 'border-[#E7E1D8] bg-white text-stone-600'
                }`}
              >
                <CreditCard className="h-3 w-3" />
                入數 ({listData?.counts.payment_proof ?? 0})
              </button>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-[#E7E1D8]/60 max-h-[580px]">
            {listLoading ? (
              <div className="p-6 text-center text-xs text-stone-400">載入對話中…</div>
            ) : !listData?.threads.length ? (
              <div className="p-8 text-center space-y-2">
                <MessageCircle className="h-8 w-8 text-stone-300 mx-auto" />
                <div className="text-xs font-semibold text-stone-500">暫無符合條件的查詢</div>
                <p className="text-[11px] text-stone-400">
                  連線 Gmail 後按「同步郵件」，或按「快速 AI 草稿」直接貼上 WhatsApp 查詢。
                </p>
              </div>
            ) : (
              listData.threads.map((t) => {
                const badge = CHANNEL_BADGE[t.channel] || {
                  label: t.channel,
                  cls: 'bg-stone-100 text-stone-600 border-stone-200',
                }
                const active = activeThreadId === t.id
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => {
                      setSelectedId(t.id)
                      setReplyText('')
                      setAiBanner('')
                      setProofAnalysis(null)
                    }}
                    className={`w-full text-left p-3.5 transition-colors ${
                      active ? 'bg-[#F3ECE1]/80' : 'hover:bg-[#FAF8F5]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5 mb-1">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className={`rounded-md border px-1.5 py-0.2 text-[10px] font-bold ${badge.cls}`}>
                          {badge.label}
                        </span>
                        {t.mailbox_tag && (
                          <span className="rounded-md bg-stone-100 px-1.5 py-0.2 text-[10px] font-semibold text-stone-600 truncate">
                            {t.mailbox_tag}
                          </span>
                        )}
                        {t.is_payment_proof && (
                          <span className="rounded-md bg-amber-100 px-1.5 py-0.2 text-[10px] font-bold text-amber-900">
                            💳 入數
                          </span>
                        )}
                      </div>
                      {t.unread_count > 0 && (
                        <span className="h-2 w-2 rounded-full bg-amber-600 shrink-0" />
                      )}
                    </div>
                    <div className="font-bold text-xs text-stone-900 truncate">{t.customer_name}</div>
                    {t.subject && (
                      <div className="text-[11px] font-semibold text-stone-700 truncate mt-0.5">{t.subject}</div>
                    )}
                    <div className="text-[11px] text-stone-500 line-clamp-2 mt-0.5">{t.last_message_preview}</div>
                  </button>
                )
              })
            )}
          </div>
        </div>

        {/* CENTER PANE: Conversation Thread + AI Co-Pilot Composer */}
        <div className="lg:col-span-6 rounded-3xl border border-[#E7E1D8] bg-white flex flex-col overflow-hidden">
          {!activeThread ? (
            <div className="flex-1 flex flex-col items-center justify-center p-10 text-center space-y-3">
              <div className="h-14 w-14 rounded-2xl bg-amber-50 text-amber-700 flex items-center justify-center">
                <Sparkles className="h-7 w-7" />
              </div>
              <h2 className="text-base font-bold text-stone-900">選擇左側對話，或立即使用「快速 AI 草稿」</h2>
              <p className="text-xs text-stone-500 max-w-md leading-relaxed">
                點開任何客人電郵或訊息後，右側會自動比對該客人的 Shopify 實時訂單，下方可一鍵用 Gemini 4 Hydrogen 生成廣東話 / 英文回覆草稿。
              </p>
              <div className="flex gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setScratchOpen(true)}
                  className="rounded-xl bg-amber-700 px-4 py-2 text-xs font-bold text-white hover:bg-amber-800"
                >
                  開啟快速 AI 草稿
                </button>
                <button
                  type="button"
                  onClick={() => setKbOpen(true)}
                  className="rounded-xl border border-[#E7E1D8] px-4 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5]"
                >
                  管理知識庫 & 同步產品
                </button>
              </div>
            </div>
          ) : (
            <>
              {/* Thread Header */}
              <div className="px-5 py-3.5 border-b border-[#E7E1D8] bg-[#FAF8F5]/70 flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h2 className="text-sm font-bold text-stone-900 truncate">{activeThread.customer_name}</h2>
                    {activeThread.is_payment_proof && (
                      <span className="rounded-full bg-amber-100 border border-amber-300 px-2 py-0.5 text-[10px] font-bold text-amber-900">
                        💳 付款證明
                      </span>
                    )}
                    {!activeThread.within_24h && activeThread.channel !== 'gmail' && (
                      <span className="rounded-full bg-rose-50 border border-rose-200 px-2 py-0.5 text-[10px] font-bold text-rose-700">
                        已超過 24 小時 API 視窗（請於手機 App 回覆）
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-stone-500 truncate mt-0.5">
                    {activeThread.subject || '—'} · {activeThread.customer_email || activeThread.customer_phone || activeThread.customer_handle}
                  </div>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() =>
                      patchThreadMut.mutate({ is_payment_proof: !activeThread.is_payment_proof })
                    }
                    className={`rounded-lg border px-2.5 py-1 text-[11px] font-semibold ${
                      activeThread.is_payment_proof
                        ? 'border-amber-400 bg-amber-50 text-amber-900'
                        : 'border-[#E7E1D8] bg-white text-stone-600'
                    }`}
                  >
                    💳 入數標記
                  </button>
                  <select
                    value={activeThread.status}
                    onChange={(e) => patchThreadMut.mutate({ status: e.target.value })}
                    className="rounded-lg border border-[#E7E1D8] bg-white px-2.5 py-1 text-[11px] font-bold text-stone-800"
                  >
                    <option value="open">未回覆</option>
                    <option value="pending">跟進中</option>
                    <option value="resolved">已解決</option>
                  </select>
                </div>
              </div>

              {/* Messages Scroll */}
              <div className="flex-1 overflow-y-auto p-5 space-y-3 bg-[#FAF8F5]/30 max-h-[360px]">
                {detailFetching && !detail ? (
                  <div className="text-center text-xs text-stone-400 py-8">載入訊息中…</div>
                ) : (
                  (detail?.messages || []).map((m) => (
                    <div
                      key={m.id}
                      className={`flex flex-col ${m.direction === 'out' ? 'items-end' : 'items-start'}`}
                    >
                      <div
                        className={`max-w-[88%] rounded-2xl px-4 py-3 text-xs leading-relaxed whitespace-pre-wrap shadow-2xs ${
                          m.direction === 'out'
                            ? 'bg-[#F3ECE1] text-stone-900 border border-amber-200/70'
                            : 'bg-white text-stone-800 border border-[#E7E1D8]'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-4 text-[10px] text-stone-400 mb-1">
                          <span className="font-semibold text-stone-600">{m.sender_name || (m.direction === 'out' ? 'CS' : '客人')}</span>
                          <span className="tabular-nums">{m.created_at.replace('T', ' ').slice(0, 16)}</span>
                        </div>
                        <div>{m.body_text}</div>

                        {/* Inline Attachments (Payment Proofs / Images / PDFs) */}
                        {m.attachments.length > 0 && (
                          <div className="mt-2.5 space-y-2 border-t border-[#E7E1D8]/70 pt-2">
                            {m.attachments.map((att, idx) => {
                              const isImg = att.mime_type.startsWith('image/')
                              const proxyUrl =
                                att.message_id && att.attachment_id
                                  ? `/api/inbox/attachments/${encodeURIComponent(att.message_id)}/${encodeURIComponent(
                                      att.attachment_id,
                                    )}?mime_type=${encodeURIComponent(att.mime_type)}`
                                  : att.url || ''
                              return (
                                <div key={idx} className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] p-2 space-y-1.5">
                                  <div className="flex items-center justify-between gap-2 text-[11px]">
                                    <span className="inline-flex items-center gap-1 font-semibold text-stone-700 truncate">
                                      <Paperclip className="h-3 w-3 text-amber-700" />
                                      {att.filename}
                                    </span>
                                    <div className="flex items-center gap-1.5 shrink-0">
                                      {isImg && att.message_id && att.attachment_id && meta?.ai.gemini_ready && (
                                        <button
                                          type="button"
                                          onClick={() => handleAnalyzeAttachment(att)}
                                          className="rounded-md bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900 hover:bg-amber-200"
                                        >
                                          ✨ AI 讀金額
                                        </button>
                                      )}
                                      {proxyUrl && (
                                        <a
                                          href={proxyUrl}
                                          target="_blank"
                                          rel="noreferrer"
                                          className="text-amber-700 hover:underline inline-flex items-center gap-0.5"
                                        >
                                          開啟 <ExternalLink className="h-2.5 w-2.5" />
                                        </a>
                                      )}
                                    </div>
                                  </div>
                                  {isImg && proxyUrl && (
                                    <img
                                      src={proxyUrl}
                                      alt={att.filename}
                                      onClick={() => setZoomImgUrl(proxyUrl)}
                                      className="max-h-48 rounded-lg border border-stone-200 cursor-zoom-in object-contain bg-white"
                                    />
                                  )}
                                </div>
                              )
                            })}
                          </div>
                        )}
                      </div>
                    </div>
                  ))
                )}

                {proofAnalysis && (
                  <div className="rounded-2xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
                    <div className="font-bold mb-1">✨ AI 入數紙識別結果</div>
                    <div className="grid grid-cols-2 gap-1 text-[11px]">
                      <div>方式：{String(proofAnalysis.method || '—')}</div>
                      <div>金額：HK$ {String(proofAnalysis.amount_hkd || '—')}</div>
                      <div>日期：{String(proofAnalysis.date || '—')}</div>
                      <div>參考編號：{String(proofAnalysis.reference || '—')}</div>
                    </div>
                  </div>
                )}
              </div>

              {/* AI Co-Pilot + Quick Replies + Reply Composer */}
              <div className="border-t border-[#E7E1D8] bg-white p-4 space-y-2.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  {TONE_BUTTONS.map((tb) => (
                    <button
                      key={tb.id}
                      type="button"
                      disabled={aiDraftMut.isPending}
                      onClick={() => aiDraftMut.mutate(tb.id)}
                      className="rounded-full border border-amber-200 bg-amber-50/70 px-2.5 py-1 text-[11px] font-bold text-amber-900 hover:bg-amber-100 disabled:opacity-40 transition-colors"
                    >
                      {tb.label}
                    </button>
                  ))}

                  {(kbData?.entries || []).length > 0 && (
                    <select
                      defaultValue=""
                      onChange={(e) => {
                        const chosen = kbData?.entries.find((k) => String(k.id) === e.target.value)
                        if (chosen) {
                          setReplyText((prev) =>
                            prev ? `${prev}\n\n${chosen.content_zh || chosen.content_en}` : chosen.content_zh || chosen.content_en,
                          )
                        }
                        e.target.value = ''
                      }}
                      className="ml-auto rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2 py-1 text-[11px] font-semibold text-stone-700 max-w-[160px]"
                    >
                      <option value="">＋ 插入快捷回覆…</option>
                      {(kbData?.entries || []).slice(0, 30).map((k) => (
                        <option key={k.id} value={k.id}>
                          [{k.category}] {k.title}
                        </option>
                      ))}
                    </select>
                  )}
                </div>

                <input
                  value={aiExtraNote}
                  onChange={(e) => setAiExtraNote(e.target.value)}
                  placeholder="給 AI 的補充指示（選填，例：提醒客人最少訂 10 個、用禮貌書面語、叫佢提供電話）"
                  className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/60 px-3 py-1.5 text-[11px] text-stone-800 placeholder:text-stone-400 focus:bg-white focus:border-amber-500 focus:outline-none"
                />

                {aiBanner && (
                  <div className="rounded-xl bg-amber-50/70 border border-amber-200/70 px-3 py-1.5 text-[11px] text-amber-950">
                    {aiBanner}
                  </div>
                )}

                <textarea
                  rows={4}
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                  placeholder="輸入回覆，或按上方按鈕讓 Gemini 4 Hydrogen 一鍵草擬…"
                  className="w-full rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5]/50 px-3.5 py-2.5 text-xs text-stone-900 focus:bg-white focus:border-amber-500 focus:outline-none"
                />

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="inline-flex items-center gap-1.5 text-xs text-stone-600 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={resolveAfterSend}
                        onChange={(e) => setResolveAfterSend(e.target.checked)}
                        className="accent-amber-700"
                      />
                      回覆後標記已解決
                    </label>
                    <label className="inline-flex items-center gap-1.5 text-xs text-amber-800 font-medium cursor-pointer">
                      <input
                        type="checkbox"
                        checked={saveAsStyle}
                        onChange={(e) => setSaveAsStyle(e.target.checked)}
                        className="accent-amber-700"
                      />
                      ✨ 存為公司 AI 語氣範本
                    </label>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={!replyText.trim()}
                      onClick={() => copyToClipboard(replyText)}
                      className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-40"
                    >
                      <Copy className="h-3.5 w-3.5" />
                      複製
                    </button>
                    <button
                      type="button"
                      disabled={!replyText.trim() || replyMut.isPending}
                      onClick={() => replyMut.mutate()}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-1.5 text-xs font-bold text-white hover:bg-amber-800 disabled:opacity-40"
                    >
                      <Send className="h-3.5 w-3.5" />
                      {replyMut.isPending ? '傳送中…' : '傳送 / 儲存回覆'}
                    </button>
                  </div>
                </div>
              </div>
            </>
          )}
        </div>

        {/* RIGHT PANE: Auto-Matched Live Shopify Orders */}
        <div className="lg:col-span-3 rounded-3xl border border-[#E7E1D8] bg-white flex flex-col overflow-hidden">
          <div className="px-4 py-3.5 border-b border-[#E7E1D8] bg-[#FAF8F5]/70">
            <h3 className="text-xs font-bold text-stone-900 flex items-center gap-1.5">
              <Package className="h-4 w-4 text-amber-700" />
              客人實時 Shopify 訂單
            </h3>
            <p className="text-[11px] text-stone-400 mt-0.5">
              自動以電郵、+852 電話或訂單編號配對
            </p>
          </div>

          <div className="flex-1 overflow-y-auto p-3.5 space-y-3 max-h-[580px]">
            {!detail?.matched_orders.length ? (
              <div className="py-10 text-center text-xs text-stone-400">
                暫未自動配對到相關訂單
              </div>
            ) : (
              detail.matched_orders.map((o) => {
                const isPending = o.payment_status.toUpperCase() === 'PENDING'
                return (
                  <div
                    key={o.shopify_order_id}
                    className={`rounded-2xl border p-3.5 space-y-2 ${
                      isPending ? 'border-rose-200 bg-rose-50/30' : 'border-[#E7E1D8] bg-[#FAF8F5]/50'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <button
                        type="button"
                        onClick={() => onSelectOrder(o as unknown as OrderRecord)}
                        className="font-bold text-sm text-amber-800 hover:underline tabular-nums"
                      >
                        {o.order_name}
                      </button>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                          isPending
                            ? 'bg-rose-100 text-rose-700'
                            : 'bg-emerald-100 text-emerald-800'
                        }`}
                      >
                        {o.payment_status}
                      </span>
                    </div>

                    <div className="text-[11px] text-stone-600 space-y-0.5">
                      <div className="font-semibold text-stone-800">
                        {o.pickup_date || '無日期'} {o.time_slot} · {o.shop_label}
                      </div>
                      <div className="whitespace-pre-line text-stone-600 line-clamp-4">{o.display_items}</div>
                      {o.birthday_plate && (
                        <div className="text-amber-900 font-semibold">🎂 生日牌：{o.birthday_plate}</div>
                      )}
                    </div>

                    <div className="pt-1 flex flex-col gap-1.5">
                      {isPending && activeThreadId && (
                        <button
                          type="button"
                          disabled={confirmPayMut.isPending}
                          onClick={() => confirmPayMut.mutate(o.shopify_order_id)}
                          className="w-full inline-flex items-center justify-center gap-1 rounded-xl bg-emerald-700 px-3 py-1.5 text-[11px] font-bold text-white hover:bg-emerald-800"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          核對入數 → 標記 PAID + 草擬回覆
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => onSelectOrder(o as unknown as OrderRecord)}
                        className="w-full rounded-xl border border-[#E7E1D8] bg-white py-1 text-[11px] font-semibold text-stone-700 hover:bg-stone-50"
                      >
                        開啟訂單詳情 / 修改
                      </button>
                    </div>
                  </div>
                )
              })
            )}
          </div>
        </div>
      </div>

      {/* QUICK AI SCRATCHPAD MODAL (for WhatsApp / IG paste) */}
      {scratchOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/50 backdrop-blur-xs p-4"
          onClick={() => setScratchOpen(false)}
        >
          <div
            className="w-full max-w-2xl rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-2xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-stone-900 flex items-center gap-1.5">
                  <Sparkles className="h-4 w-4 text-amber-700" />
                  快速 AI 回覆草稿（貼上 WhatsApp / IG 客人查詢）
                </h3>
                <p className="text-xs text-stone-500">
                  自動配對客人電話/訂單編號並結合產品與快捷回覆生成草稿，一鍵複製貼上！
                </p>
              </div>
              <button type="button" onClick={() => setScratchOpen(false)} className="text-stone-400 hover:text-stone-800">
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <input
                value={spPhone}
                onChange={(e) => setSpPhone(e.target.value)}
                placeholder="客人電話（選填，例：91234567，自動配對訂單）"
                className="rounded-xl border border-[#E7E1D8] px-3 py-2 text-xs"
              />
              <select
                value={spTone}
                onChange={(e) => setSpTone(e.target.value)}
                className="rounded-xl border border-[#E7E1D8] px-3 py-2 text-xs font-semibold"
              >
                {TONE_BUTTONS.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>

            <textarea
              rows={3}
              value={spText}
              onChange={(e) => setSpText(e.target.value)}
              placeholder="貼上客人的 WhatsApp / IG 訊息（例如：你好，請問 #15820 可唔可以改星期日太古拎？同埋想問開心果蛋糕有無果仁？）"
              className="w-full rounded-2xl border border-[#E7E1D8] p-3 text-xs focus:border-amber-500 focus:outline-none"
            />

            <input
              value={spExtraNote}
              onChange={(e) => setSpExtraNote(e.target.value)}
              placeholder="給 AI 的補充指示（選填，例：講明最少訂10個、須提早兩日落單、改用書面語）"
              className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/60 px-3 py-2 text-xs text-stone-800 focus:bg-white focus:border-amber-500 focus:outline-none"
            />

            <div className="flex justify-end">
              <button
                type="button"
                disabled={!spText.trim() || scratchMut.isPending}
                onClick={() => scratchMut.mutate()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-bold text-white hover:bg-amber-800 disabled:opacity-40"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {scratchMut.isPending ? '生成中…' : '立即生成草稿'}
              </button>
            </div>

            {spOrders.length > 0 && (
              <div className="rounded-xl bg-[#FAF8F5] border border-[#E7E1D8] px-3 py-2 text-[11px] text-stone-700">
                已自動配對訂單：
                {spOrders.map((o) => ` ${o.order_name} (${o.pickup_date} ${o.shop_label} · ${o.payment_status})`).join(' / ')}
              </div>
            )}

            {spDraft && (
              <div className="space-y-2">
                <textarea
                  rows={5}
                  value={spDraft}
                  onChange={(e) => setSpDraft(e.target.value)}
                  className="w-full rounded-2xl border border-amber-300 bg-amber-50/40 p-3 text-xs text-stone-900"
                />
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => copyToClipboard(spDraft)}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-stone-900 px-4 py-2 text-xs font-bold text-white hover:bg-stone-800"
                  >
                    <Copy className="h-3.5 w-3.5" />
                    一鍵複製貼上 WhatsApp
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* MANUAL INQUIRY MODAL */}
      {manualOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/50 backdrop-blur-xs p-4"
          onClick={() => setManualOpen(false)}
        >
          <div
            className="w-full max-w-lg rounded-3xl border border-[#E7E1D8] bg-white p-6 shadow-2xl space-y-3"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-stone-900">手動記錄客人查詢</h3>
              <button type="button" onClick={() => setManualOpen(false)}>
                <X className="h-4 w-4 text-stone-400" />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <select
                value={mChannel}
                onChange={(e) => setMChannel(e.target.value)}
                className="rounded-xl border border-[#E7E1D8] px-3 py-2 text-xs font-semibold"
              >
                <option value="whatsapp">WhatsApp</option>
                <option value="instagram">Instagram DM</option>
                <option value="messenger">Facebook Messenger</option>
                <option value="gmail">Gmail</option>
              </select>
              <input
                value={mName}
                onChange={(e) => setMName(e.target.value)}
                placeholder="客人稱呼"
                className="rounded-xl border border-[#E7E1D8] px-3 py-2 text-xs"
              />
              <input
                value={mPhone}
                onChange={(e) => setMPhone(e.target.value)}
                placeholder="電話 (例: 91234567)"
                className="rounded-xl border border-[#E7E1D8] px-3 py-2 text-xs"
              />
              <input
                value={mEmail}
                onChange={(e) => setMEmail(e.target.value)}
                placeholder="電郵 (選填)"
                className="rounded-xl border border-[#E7E1D8] px-3 py-2 text-xs"
              />
            </div>
            <textarea
              rows={4}
              value={mBody}
              onChange={(e) => setMBody(e.target.value)}
              placeholder="輸入客人查詢內容（如有訂單編號如 #15820 會自動配對）"
              className="w-full rounded-2xl border border-[#E7E1D8] p-3 text-xs"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setManualOpen(false)}
                className="rounded-xl border border-[#E7E1D8] px-4 py-2 text-xs font-semibold text-stone-600"
              >
                取消
              </button>
              <button
                type="button"
                disabled={!mBody.trim() || manualMut.isPending}
                onClick={() => manualMut.mutate()}
                className="rounded-xl bg-amber-700 px-4 py-2 text-xs font-bold text-white hover:bg-amber-800"
              >
                建立對話
              </button>
            </div>
          </div>
        </div>
      )}

      {/* KNOWLEDGE BASE / PRODUCTS / STYLE DRAWER */}
      {kbOpen && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-stone-900/40 backdrop-blur-xs"
          onClick={() => setKbOpen(false)}
        >
          <div
            className="w-full max-w-2xl bg-white h-full overflow-y-auto p-6 shadow-2xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[#E7E1D8] pb-3">
              <div>
                <h3 className="text-base font-bold text-stone-900">AI 知識庫、Shopify 產品目錄與客服語氣</h3>
                <p className="text-xs text-stone-500">所有資料自動提供給 Gemini 4 Hydrogen 作為回覆依據</p>
              </div>
              <button type="button" onClick={() => setKbOpen(false)}>
                <X className="h-5 w-5 text-stone-400" />
              </button>
            </div>

            <div className="flex items-center gap-1.5">
              {[
                { id: 'kb' as const, label: `快捷回覆 & FAQ (${meta?.counts.kb_entries ?? 0})` },
                { id: 'products' as const, label: `Shopify 產品 (${meta?.counts.shopify_products ?? 0})` },
                { id: 'style' as const, label: `客服語氣範本 (${meta?.counts.style_samples ?? 0})` },
              ].map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setKbTab(t.id)}
                  className={`rounded-xl px-3.5 py-2 text-xs font-bold ${
                    kbTab === t.id ? 'bg-[#F3ECE1] text-stone-900' : 'text-stone-500 hover:bg-stone-100'
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {kbTab === 'kb' && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    value={kbSearch}
                    onChange={(e) => setKbSearch(e.target.value)}
                    placeholder="搜尋快捷回覆…"
                    className="flex-1 rounded-xl border border-[#E7E1D8] px-3 py-1.5 text-xs"
                  />
                  {meta?.cs_quick_reply_sheet_ready && (
                    <button
                      type="button"
                      disabled={syncKbMut.isPending}
                      onClick={() => syncKbMut.mutate()}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-amber-800"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${syncKbMut.isPending ? 'animate-spin' : ''}`} />
                      同步 CS Quick Reply 試算表
                    </button>
                  )}
                </div>

                {/* Add Manual KB Form */}
                <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5] p-4 space-y-2">
                  <div className="text-xs font-bold text-stone-800">新增店舖知識 / 快捷回覆</div>
                  <div className="grid grid-cols-3 gap-2">
                    <input
                      value={kbCat}
                      onChange={(e) => setKbCat(e.target.value)}
                      placeholder="分類（例：分店地址）"
                      className="rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs"
                    />
                    <input
                      value={kbTitle}
                      onChange={(e) => setKbTitle(e.target.value)}
                      placeholder="標題（例：五間分店地址及營業時間）"
                      className="col-span-2 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs"
                    />
                  </div>
                  <textarea
                    rows={2}
                    value={kbZh}
                    onChange={(e) => setKbZh(e.target.value)}
                    placeholder="中文內容 / 快捷回覆正文"
                    className="w-full rounded-xl border border-[#E7E1D8] bg-white p-2.5 text-xs"
                  />
                  <div className="flex gap-2">
                    <input
                      value={kbEn}
                      onChange={(e) => setKbEn(e.target.value)}
                      placeholder="英文版本（選填）"
                      className="flex-1 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1.5 text-xs"
                    />
                    <button
                      type="button"
                      disabled={!kbTitle.trim() || saveKbMut.isPending}
                      onClick={() => saveKbMut.mutate()}
                      className="rounded-xl bg-stone-900 px-4 py-1.5 text-xs font-bold text-white"
                    >
                      儲存
                    </button>
                  </div>
                </div>

                <div className="space-y-2">
                  {(kbData?.entries || []).map((e) => (
                    <div key={e.id} className="rounded-2xl border border-[#E7E1D8] p-3 text-xs space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <span className="rounded-md bg-[#F3ECE1] px-2 py-0.5 text-[10px] font-bold text-stone-800">
                            {e.category}
                          </span>
                          <span className="font-bold text-stone-900">{e.title}</span>
                          {e.source === 'google_sheet' && (
                            <span className="text-[10px] text-emerald-700 font-semibold">Sheet 同步</span>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => delKbMut.mutate(e.id)}
                          className="text-stone-400 hover:text-rose-600"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <div className="text-stone-600 whitespace-pre-wrap">{e.content_zh || e.content_en}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {kbTab === 'products' && (
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  <input
                    value={prodSearch}
                    onChange={(e) => setProdSearch(e.target.value)}
                    placeholder="搜尋 Shopify 產品名稱 / 成分 / 標籤…"
                    className="flex-1 rounded-xl border border-[#E7E1D8] px-3 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    disabled={syncProdMut.isPending}
                    onClick={() => syncProdMut.mutate()}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-1.5 text-xs font-bold text-white hover:bg-amber-800"
                  >
                    <ShoppingBag className="h-3.5 w-3.5" />
                    {syncProdMut.isPending ? '同步中…' : '立即同步 Shopify 產品'}
                  </button>
                </div>

                <div className="space-y-2">
                  {(prodData?.products || []).map((p) => (
                    <div key={p.shopify_product_id} className="rounded-2xl border border-[#E7E1D8] p-3 flex gap-3 text-xs">
                      {p.image_url && (
                        <img
                          src={p.image_url}
                          alt={p.title}
                          className="h-14 w-14 rounded-xl object-cover shrink-0 border border-stone-200"
                        />
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-stone-900 truncate">{p.title}</span>
                          <span className="font-bold text-amber-800 shrink-0 tabular-nums">{p.price_range}</span>
                        </div>
                        <div className="text-[11px] text-stone-500 line-clamp-2 mt-0.5">{p.body_text}</div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {kbTab === 'style' && (
              <div className="space-y-4">
                <div className="rounded-2xl border border-amber-200 bg-amber-50/50 p-3.5 text-xs space-y-2.5">
                  <div className="text-amber-950 font-medium">
                    讓 AI 優先模仿過往真實客服（如 Milly / Carmen）的語氣與做法：可先匯入 Google Groups 歷史紀錄作基準，日後同事登入再補學最新回覆！
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <label className="inline-flex items-center gap-1.5 rounded-xl bg-stone-900 px-3 py-1.5 text-xs font-bold text-white hover:bg-stone-800 cursor-pointer">
                      <span>{importMboxMut.isPending ? '解析中…' : '匯入 Google Groups (.mbox)'}</span>
                      <input
                        type="file"
                        accept=".mbox,.eml,.txt"
                        className="hidden"
                        disabled={importMboxMut.isPending}
                        onChange={(e) => {
                          const f = e.target.files?.[0]
                          if (f) importMboxMut.mutate(f)
                          e.target.value = ''
                        }}
                      />
                    </label>
                    {meta?.channels.gmail_connected && (
                      <button
                        type="button"
                        disabled={learnStyleMut.isPending}
                        onClick={() => learnStyleMut.mutate()}
                        className="rounded-xl bg-amber-700 px-3 py-1.5 text-xs font-bold text-white hover:bg-amber-800 shrink-0"
                      >
                        從 Gmail 已寄出學習 (近 3 年)
                      </button>
                    )}
                  </div>
                </div>

                <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5] p-4 space-y-2">
                  <div className="text-xs font-bold text-stone-800">手動貼上優秀過往回覆作語氣參考</div>
                  <input
                    value={styleStaff}
                    onChange={(e) => setStyleStaff(e.target.value)}
                    placeholder="同事名稱（選填，例：Milly）"
                    className="w-full rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs"
                  />
                  <textarea
                    rows={3}
                    value={styleReply}
                    onChange={(e) => setStyleReply(e.target.value)}
                    placeholder="貼上一則平時最滿意的真實客人回覆（AI 會模仿這個語氣與禮貌格式）"
                    className="w-full rounded-xl border border-[#E7E1D8] bg-white p-2.5 text-xs"
                  />
                  <div className="flex justify-end">
                    <button
                      type="button"
                      disabled={!styleReply.trim() || addStyleMut.isPending}
                      onClick={() => addStyleMut.mutate()}
                      className="rounded-xl bg-stone-900 px-4 py-1.5 text-xs font-bold text-white"
                    >
                      加入語氣庫
                    </button>
                  </div>
                </div>

                <div className="space-y-2">
                  {(styleData?.samples || []).map((s) => (
                    <div key={s.id} className="rounded-2xl border border-[#E7E1D8] p-3 text-xs space-y-1">
                      <div className="flex items-center justify-between text-[11px] text-stone-400">
                        <span className="font-bold text-stone-700">{s.staff_name || 'CS Team'}</span>
                        <button
                          type="button"
                          onClick={async () => {
                            await api.deleteStyleSample(s.id)
                            qc.invalidateQueries({ queryKey: ['inbox-styles'] })
                          }}
                          className="hover:text-rose-600"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <div className="text-stone-700 whitespace-pre-wrap">{s.staff_reply}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Fullscreen Payment Proof Image Zoom */}
      {zoomImgUrl && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/80 p-6"
          onClick={() => setZoomImgUrl(null)}
        >
          <img
            src={zoomImgUrl}
            alt="Payment proof"
            className="max-h-[90vh] max-w-[90vw] rounded-2xl shadow-2xl object-contain"
          />
        </div>
      )}
    </div>
  )
}
