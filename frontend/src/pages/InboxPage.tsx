import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  Mail,
  MessageSquare,
  Package,
  Plus,
  RefreshCw,
  Sparkles,
  Upload,
  Users,
} from 'lucide-react'
import { api } from '../api'
import { InboxConversation } from '../components/inbox/InboxConversation'
import { InboxKbDrawer } from '../components/inbox/InboxKbDrawer'
import {
  InboxImageLightbox,
  InboxManualModal,
  InboxScratchpadModal,
} from '../components/inbox/InboxModals'
import { InboxOrderSidebar } from '../components/inbox/InboxOrderSidebar'
import { InboxThreadList } from '../components/inbox/InboxThreadList'
import { ConfirmDialog, PageHeader, useToast } from '../components/ui'
import type { InboxAttachment, InboxThread, OrderRecord, UserRole } from '../types'

interface InboxPageProps {
  onSelectOrder: (order: OrderRecord) => void
  userRole: UserRole
}

type MobilePane = 'list' | 'chat' | 'orders'

export function InboxPage({ onSelectOrder, userRole }: InboxPageProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const [searchParams, setSearchParams] = useSearchParams()
  const isAdmin = userRole === 'admin'

  const initialThreadParam = Number(searchParams.get('thread') || '') || null

  // Filters & active selection
  const [channelFilter, setChannelFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState(initialThreadParam ? 'all' : 'open')
  const [proofOnly, setProofOnly] = useState(false)
  const [sortOrder, setSortOrder] = useState<'desc' | 'asc'>('desc')
  const [searchQ, setSearchQ] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(initialThreadParam)
  const [mobilePane, setMobilePane] = useState<MobilePane>(initialThreadParam ? 'chat' : 'list')

  useEffect(() => {
    const raw = searchParams.get('thread')
    if (!raw) return
    const parsed = Number(raw)
    if (parsed > 0) {
      setSelectedId(parsed)
      setStatusFilter('all')
      setMobilePane('chat')
      const next = new URLSearchParams(searchParams)
      next.delete('thread')
      setSearchParams(next, { replace: true })
    }
  }, [searchParams, setSearchParams])

  // Per-thread draft preservation & composer state
  const [draftsByThread, setDraftsByThread] = useState<Record<number, string>>({})
  const [aiExtraNote, setAiExtraNote] = useState('')
  const [aiUsed, setAiUsed] = useState(false)
  const [resolveAfterSend, setResolveAfterSend] = useState(false)
  const [saveAsStyle, setSaveAsStyle] = useState(false)
  const [aiBanner, setAiBanner] = useState('')
  const [analyzingAttKey, setAnalyzingAttKey] = useState<string | null>(null)
  const [proofAnalysis, setProofAnalysis] = useState<Record<string, unknown> | null>(null)

  // Modals / Drawers
  const [scratchOpen, setScratchOpen] = useState(false)
  const [kbOpen, setKbOpen] = useState(false)
  const [manualOpen, setManualOpen] = useState(false)
  const [disconnectOpen, setDisconnectOpen] = useState(false)
  const [dismissOpen, setDismissOpen] = useState(false)
  const [zoomImgUrl, setZoomImgUrl] = useState<string | null>(null)
  const contactFileInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (!dismissOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setDismissOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [dismissOpen])

  const { data: meta } = useQuery({
    queryKey: ['inbox-meta'],
    queryFn: api.getInboxMeta,
  })

  const { data: listData, isLoading: listLoading } = useQuery({
    queryKey: ['inbox-threads', channelFilter, statusFilter, proofOnly, searchQ, sortOrder],
    queryFn: () =>
      api.listInboxThreads({
        channel: channelFilter,
        status: statusFilter,
        paymentProofOnly: proofOnly,
        q: searchQ,
        sort: sortOrder,
      }),
    refetchInterval: 8_000,
    refetchIntervalInBackground: false,
  })

  const activeThreadId = selectedId ?? listData?.threads[0]?.id ?? null
  const replyText = activeThreadId ? draftsByThread[activeThreadId] || '' : ''

  const setActiveReplyText = (next: string) => {
    if (!activeThreadId) return
    setDraftsByThread((prev) => ({ ...prev, [activeThreadId]: next }))
  }

  const { data: detail, isFetching: detailFetching } = useQuery({
    queryKey: ['inbox-thread', activeThreadId],
    queryFn: () => api.getInboxThread(activeThreadId!),
    enabled: Boolean(activeThreadId),
    refetchInterval: 8_000,
    refetchIntervalInBackground: false,
  })

  // Auto-load pre-generated AI draft into composer (human-check before send!) when opening an unanswered thread
  useEffect(() => {
    const th = detail?.thread
    if (!th || !th.ai_draft || th.status !== 'open') return
    if (draftsByThread[th.id] !== undefined) return
    setDraftsByThread((prev) => ({ ...prev, [th.id]: th.ai_draft || '' }))
    setAiUsed(true)
    setAiBanner('AI 已預先草擬回覆（請核對內容後按「傳送」，系統絕不會未經確認自動發出）')
  }, [detail?.thread, draftsByThread])

  const { data: kbQuickData } = useQuery({
    queryKey: ['inbox-kb', ''],
    queryFn: () => api.listKbEntries(''),
    enabled: Boolean(activeThreadId),
  })

  const syncMetaMut = useMutation({
    mutationFn: api.syncMetaInbox,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      if (res.status === 'ok') {
        const warnPart =
          res.warnings && res.warnings.length > 0 ? `（提示：${res.warnings[0]}）` : ''
        toast.success(
          `IG / FB 同步完成：FB ${res.messenger_threads} 個、IG ${res.instagram_threads} 個對話（共 ${res.messages_synced} 則新訊息）${warnPart}`,
        )
      } else {
        toast.info(res.detail || '尚未設定 Meta Page Token')
      }
    },
    onError: (err) => toast.error(`同步 IG / FB 失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const syncGmailMut = useMutation({
    mutationFn: api.syncGmailInbox,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      if (res.status === 'ok') {
        const purgedPart =
          res.purged_existing && res.purged_existing > 0
            ? `，清理 ${res.purged_existing} 封系統郵件`
            : ''
        const resolvedPart =
          res.auto_resolved && res.auto_resolved > 0
            ? `，將 ${res.auto_resolved} 封已回覆／逾 3 個月郵件移至「已解決」`
            : ''
        toast.success(
          `Gmail 同步完成：新增 ${res.synced} 封查詢（略過 ${res.skipped_junk ?? 0} 封非客人${purgedPart}${resolvedPart}）`,
        )
      } else {
        toast.info(res.detail || '尚未連線 Gmail 帳號')
      }
    },
    onError: (err) => toast.error(`同步郵件失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const dismissThreadMut = useMutation({
    mutationFn: (blockScope: 'dismiss_only' | 'email' | 'domain') =>
      api.dismissInboxThread(activeThreadId!, blockScope),
    onSuccess: (res) => {
      setDismissOpen(false)
      setSelectedId(null)
      setMobilePane('list')
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      if (res.blocked_pattern) {
        toast.success(
          `已移除 ${res.removed_threads} 封非客人郵件，並永久封鎖 ${res.blocked_pattern}`,
        )
      } else {
        toast.info('已從收件箱移除此對話')
      }
    },
    onError: (err) => toast.error(`移除失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const syncWaContactsMut = useMutation({
    mutationFn: api.syncWhatsappContacts,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      if (activeThreadId) {
        qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      }
      if (res.ycloud_error) {
        toast.error(
          `YCloud 聯絡人讀取失敗 (${res.ycloud_error}) — 請檢查伺服器 .env 的 YCLOUD_API_KEY（已從 Shopify 補回 ${res.from_shopify} 個姓名，並清理 ${res.purged_unsupported_threads ?? 0} 個空白對話）`,
        )
        return
      }
      const purgedPart =
        (res.purged_unsupported_threads ?? 0) > 0 || (res.purged_unsupported_msgs ?? 0) > 0
          ? `，並清理 ${res.purged_unsupported_threads ?? 0} 個空白對話／${res.purged_unsupported_msgs ?? 0} 條無效訊息`
          : ''
      if (res.updated > 0 || (res.purged_unsupported_threads ?? 0) > 0) {
        toast.success(
          `已同步 ${res.updated} 個聯絡人姓名（YCloud ${res.from_ycloud}、Shopify ${res.from_shopify}）${purgedPart}`,
        )
      } else {
        toast.info(
          `已檢查 ${res.checked} 個 WhatsApp 對話（讀取 ${res.ycloud_contacts_fetched} 筆 YCloud 聯絡人），名稱已是最新`,
        )
      }
    },
    onError: (err) => toast.error(`同步聯絡人失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const importContactsMut = useMutation({
    mutationFn: api.importWhatsappContacts,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      if (activeThreadId) {
        qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      }
      toast.success(
        `已匯入 ${res.contacts_imported} 位手機聯絡人，立即更新了 ${res.threads_updated} 個 WhatsApp 對話名稱！`,
      )
    },
    onError: (err) => toast.error(`匯入通訊錄失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const preDraftMut = useMutation({
    mutationFn: () => api.preDraftOpenThreads(channelFilter),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      if (activeThreadId) {
        qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      }
      if (res.drafted > 0) {
        toast.success(`已為 ${res.drafted} 個未回覆對話預先草擬回覆（點開即可核對一鍵傳送）`)
      } else {
        toast.info('目前所有未回覆對話均已備妥草稿，或暫無未回覆查詢')
      }
    },
    onError: (err) => toast.error(`預擬草稿失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const disconnectGmailMut = useMutation({
    mutationFn: api.disconnectGmail,
    onSuccess: (res) => {
      setDisconnectOpen(false)
      setSelectedId(null)
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.info(`已中斷 Gmail 連線並清除 ${res.cleared_threads} 封舊郵件`)
    },
    onError: (err) => toast.error(`中斷失敗：${err instanceof Error ? err.message : String(err)}`),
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
      if (activeThreadId) {
        setDraftsByThread((prev) => {
          const copy = { ...prev }
          delete copy[activeThreadId]
          return copy
        })
      }
      setAiUsed(false)
      setSaveAsStyle(false)
      setAiBanner('')
      qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      if (res.delivered_via === 'local_record') {
        toast.info('已儲存回覆紀錄（尚未連接此渠道發送 API，可先複製貼上發送）')
      } else {
        toast.success(`已透過 ${res.delivered_via.replace('_ycloud', '').toUpperCase()} 傳送回覆`)
      }
    },
    onError: (err) => toast.error(`傳送失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const aiDraftMut = useMutation({
    mutationFn: (tone: string) =>
      api.generateThreadAiDraft(activeThreadId!, { tone, extra_note: aiExtraNote }),
    onSuccess: (res) => {
      setActiveReplyText(res.draft)
      setAiUsed(true)
      setAiBanner(
        res.warning ||
          `AI 已參考 ${res.context_used.order_count} 張訂單、${res.context_used.product_count} 項產品與 ${res.context_used.kb_count} 條知識庫生成草稿`,
      )
    },
    onError: (err) => toast.error(`生成草稿失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const patchThreadMut = useMutation({
    mutationFn: (payload: { status?: string; is_payment_proof?: boolean }) =>
      api.patchInboxThread(activeThreadId!, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
    },
    onError: (err) => toast.error(`更新失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const confirmPayMut = useMutation({
    mutationFn: (orderId: string) => api.confirmPaymentProof(activeThreadId!, orderId),
    onSuccess: (res) => {
      setActiveReplyText(res.confirmation_draft)
      setAiUsed(true)
      setAiBanner(`已標記 ${res.order.order_name} 為已付款並生成確認草稿，核對後即可傳送`)
      setMobilePane('chat')
      toast.success(`已確認 ${res.order.order_name} 入數並更新狀態`)
      qc.invalidateQueries({ queryKey: ['inbox-thread', activeThreadId] })
      qc.invalidateQueries({ queryKey: ['orders'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
    onError: (err) => toast.error(`確認入數失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const handleConnectGmail = async () => {
    try {
      const { auth_url } = await api.getGmailAuthUrl()
      window.location.href = auth_url
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err))
    }
  }

  const handleAnalyzeAttachment = async (att: InboxAttachment, attKey: string) => {
    const hasGmail = Boolean(att.message_id && att.attachment_id)
    const hasCached = Boolean(att.cached_file)
    if (!hasGmail && !hasCached) return
    setAnalyzingAttKey(attKey)
    try {
      const res = hasGmail
        ? await api.analyzePaymentProofAttachment(att.message_id!, att.attachment_id!, att.mime_type)
        : await api.analyzeCachedMediaAttachment(att.cached_file!, att.mime_type)
      if (res.analyzed && res.result) {
        setProofAnalysis(res.result)
        toast.success('已完成入數截圖金額識別')
      } else {
        toast.info(res.detail || '無法解析此入數截圖')
      }
    } catch (err) {
      toast.error(`解析入數截圖失敗：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setAnalyzingAttKey(null)
    }
  }

  const handleSelectThread = (t: InboxThread) => {
    setSelectedId(t.id)
    setAiBanner('')
    setProofAnalysis(null)
    setMobilePane('chat')
  }

  const handleCopyReply = (text: string) => {
    navigator.clipboard?.writeText(text)
    toast.success('已複製回覆文字，可直接貼上 WhatsApp / IG')
  }

  const activeThread = detail?.thread
  const matchedOrdersCount = detail?.matched_orders.length ?? 0

  return (
    <div className="space-y-4">
      {/* Compact Editorial Page Header */}
      <PageHeader
        title="AI 統一收件箱"
        subtitle="集中處理客服電郵、WhatsApp 與社群查詢，自動配對實時訂單並協助草擬回覆"
        meta={
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              title={meta?.ai.gemini_model || 'AI 助手'}
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                meta?.ai.gemini_ready
                  ? 'bg-amber-50 border-amber-200 text-amber-900'
                  : 'bg-stone-100 border-stone-200 text-stone-600'
              }`}
            >
              {meta?.ai.gemini_ready ? 'AI 助手已連線' : '本地範本模式'}
            </span>
            <span
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                meta?.channels.whatsapp_connected
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : 'bg-stone-100 border-stone-200 text-stone-500'
              }`}
            >
              WhatsApp {meta?.channels.whatsapp_connected ? '已連線' : '待設定'}
            </span>
            <span
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                meta?.channels.gmail_connected
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : 'bg-stone-100 border-stone-200 text-stone-500'
              }`}
            >
              Gmail {meta?.channels.gmail_connected ? '已連線' : '待設定'}
            </span>
            <span
              className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                meta?.channels.meta_connected
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : 'bg-stone-100 border-stone-200 text-stone-500'
              }`}
            >
              IG / FB {meta?.channels.meta_connected ? '已連線' : '待設定'}
            </span>
          </div>
        }
        actions={
          <>
            {meta?.channels.gmail_connected ? (
              <>
                <button
                  type="button"
                  disabled={syncGmailMut.isPending}
                  onClick={() => syncGmailMut.mutate()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-50 transition-colors"
                >
                  <RefreshCw className={`h-3.5 w-3.5 text-amber-700 ${syncGmailMut.isPending ? 'animate-spin' : ''}`} />
                  同步郵件
                </button>
                {isAdmin && (
                  <button
                    type="button"
                    disabled={disconnectGmailMut.isPending}
                    onClick={() => setDisconnectOpen(true)}
                    className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-2 text-xs font-semibold text-stone-500 hover:text-rose-700 hover:border-rose-200 transition-colors"
                  >
                    切換帳號
                  </button>
                )}
              </>
            ) : isAdmin && meta?.channels.gmail_oauth_ready ? (
              <button
                type="button"
                onClick={handleConnectGmail}
                className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-800 hover:bg-rose-100 transition-colors"
              >
                <Mail className="h-3.5 w-3.5" />
                連線 Gmail
              </button>
            ) : null}

            {meta?.channels.meta_connected && (
              <button
                type="button"
                disabled={syncMetaMut.isPending}
                onClick={() => syncMetaMut.mutate()}
                title="從 Meta 拉取近期 Facebook Messenger 與 Instagram DM 對話記錄"
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-50 transition-colors"
              >
                <RefreshCw className={`h-3.5 w-3.5 text-fuchsia-700 ${syncMetaMut.isPending ? 'animate-spin' : ''}`} />
                {syncMetaMut.isPending ? '同步中…' : '同步 IG/FB'}
              </button>
            )}

            {meta?.channels.whatsapp_connected && (
              <>
                <button
                  type="button"
                  disabled={syncWaContactsMut.isPending}
                  onClick={() => syncWaContactsMut.mutate()}
                  title="從手機通訊錄、YCloud 與 Shopify 訂單同步 WhatsApp 真實姓名並清理空白訊息"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-50 transition-colors"
                >
                  <Users className={`h-3.5 w-3.5 text-emerald-700 ${syncWaContactsMut.isPending ? 'animate-pulse' : ''}`} />
                  {syncWaContactsMut.isPending ? '同步中…' : '同步聯絡人'}
                </button>
                <input
                  ref={contactFileInputRef}
                  type="file"
                  accept=".vcf,.vcard,.csv"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    if (f) importContactsMut.mutate(f)
                    e.target.value = ''
                  }}
                />
                <button
                  type="button"
                  disabled={importContactsMut.isPending}
                  onClick={() => contactFileInputRef.current?.click()}
                  title="上載 iPhone / Android 匯出的 .vcf 或 .csv 通訊錄，私密儲存於本機資料庫並自動顯示聯絡人名稱"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-50 transition-colors"
                >
                  <Upload className="h-3.5 w-3.5 text-emerald-700" />
                  {importContactsMut.isPending ? '匯入中…' : '匯入通訊錄'}
                </button>
              </>
            )}

            <button
              type="button"
              onClick={() => setManualOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
            >
              <Plus className="h-3.5 w-3.5" />
              記錄查詢
            </button>

            <button
              type="button"
              onClick={() => setKbOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors tabular-nums"
            >
              <BookOpen className="h-3.5 w-3.5 text-amber-700" />
              知識庫 ({(meta?.counts.kb_entries ?? 0) + (meta?.counts.shopify_products ?? 0)})
            </button>

            <button
              type="button"
              disabled={preDraftMut.isPending}
              onClick={() => preDraftMut.mutate()}
              title="一鍵為目前未回覆的客人查詢預先草擬 AI 回覆（人手核對後才傳送）"
              className="inline-flex items-center gap-1.5 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50 transition-colors"
            >
              <Sparkles className={`h-3.5 w-3.5 text-amber-700 ${preDraftMut.isPending ? 'animate-spin' : ''}`} />
              {preDraftMut.isPending ? '預擬中…' : '預擬未回覆草稿'}
            </button>

            <button
              type="button"
              onClick={() => setScratchOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-800 shadow-xs transition-colors"
            >
              <Sparkles className="h-3.5 w-3.5" />
              快速 AI 草稿
            </button>
          </>
        }
      />

      {/* Mobile / Tablet (< lg) 3-Tab Workspace Switcher */}
      <div className="lg:hidden grid grid-cols-3 gap-1 rounded-2xl border border-[#E7E1D8] bg-white p-1 shadow-2xs">
        {[
          { id: 'list' as const, label: '對話列表', count: listData?.threads.length, icon: Users },
          { id: 'chat' as const, label: '訊息內容', count: undefined, icon: MessageSquare },
          { id: 'orders' as const, label: '客人訂單', count: matchedOrdersCount, icon: Package },
        ].map((tab) => {
          const Icon = tab.icon
          const active = mobilePane === tab.id
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setMobilePane(tab.id)}
              className={`inline-flex items-center justify-center gap-1.5 rounded-xl px-2.5 py-2 text-xs font-semibold transition-colors ${
                active ? 'bg-[#F2EADF] text-stone-900' : 'text-stone-500 hover:text-stone-800'
              }`}
            >
              <Icon className={`h-3.5 w-3.5 ${active ? 'text-amber-800' : 'text-stone-400'}`} />
              <span>{tab.label}</span>
              {tab.count !== undefined && tab.count > 0 && (
                <span className="rounded-full bg-white px-1.5 py-0.2 text-[10px] font-bold text-stone-700 tabular-nums">
                  {tab.count}
                </span>
              )}
            </button>
          )
        })}
      </div>

      {/* Viewport-Fitted 3-Pane Workspace (Desktop) / Tabbed Workspace (Mobile & Tablet) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 h-[calc(100vh-14.5rem)] min-h-[520px] lg:h-[calc(100vh-10.5rem)] lg:min-h-[560px]">
        <div className={`${mobilePane === 'list' ? 'block' : 'hidden'} lg:block lg:col-span-3 h-full min-h-0`}>
          <InboxThreadList
            listData={listData}
            isLoading={listLoading}
            activeThreadId={activeThreadId}
            searchQ={searchQ}
            statusFilter={statusFilter}
            channelFilter={channelFilter}
            proofOnly={proofOnly}
            sortOrder={sortOrder}
            onSearchChange={setSearchQ}
            onStatusChange={setStatusFilter}
            onChannelChange={setChannelFilter}
            onToggleProofOnly={() => setProofOnly((v) => !v)}
            onToggleSortOrder={() => setSortOrder((s) => (s === 'desc' ? 'asc' : 'desc'))}
            onSelectThread={handleSelectThread}
          />
        </div>

        <div className={`${mobilePane === 'chat' ? 'block' : 'hidden'} lg:block lg:col-span-6 h-full min-h-0`}>
          <InboxConversation
            thread={activeThread}
            messages={detail?.messages || []}
            isLoadingDetail={detailFetching}
            geminiReady={Boolean(meta?.ai.gemini_ready)}
            kbEntries={kbQuickData?.entries || []}
            replyText={replyText}
            aiExtraNote={aiExtraNote}
            aiBanner={aiBanner}
            resolveAfterSend={resolveAfterSend}
            saveAsStyle={saveAsStyle}
            isGeneratingAi={aiDraftMut.isPending}
            isSendingReply={replyMut.isPending}
            analyzingAttKey={analyzingAttKey}
            proofAnalysis={proofAnalysis}
            onBackToList={() => setMobilePane('list')}
            onReplyTextChange={setActiveReplyText}
            onAiExtraNoteChange={setAiExtraNote}
            onDismissAiBanner={() => setAiBanner('')}
            onToggleResolveAfterSend={setResolveAfterSend}
            onToggleSaveAsStyle={setSaveAsStyle}
            onGenerateDraft={(tone) => aiDraftMut.mutate(tone)}
            onSendReply={() => replyMut.mutate()}
            onCopyReply={handleCopyReply}
            onPatchThread={(payload) => patchThreadMut.mutate(payload)}
            onRequestDismissThread={() => setDismissOpen(true)}
            onAnalyzeAttachment={handleAnalyzeAttachment}
            onDismissProofAnalysis={() => setProofAnalysis(null)}
            onZoomImage={setZoomImgUrl}
            onOpenScratchpad={() => setScratchOpen(true)}
            onOpenKb={() => setKbOpen(true)}
          />
        </div>

        <div className={`${mobilePane === 'orders' ? 'block' : 'hidden'} lg:block lg:col-span-3 h-full min-h-0`}>
          <InboxOrderSidebar
            matchedOrders={detail?.matched_orders || []}
            activeThreadId={activeThreadId}
            confirmingPayment={confirmPayMut.isPending}
            onConfirmPayment={(orderId) => confirmPayMut.mutate(orderId)}
            onSelectOrder={onSelectOrder}
          />
        </div>
      </div>

      {/* Drawers & Modals */}
      <InboxKbDrawer open={kbOpen} meta={meta} onClose={() => setKbOpen(false)} />
      <InboxScratchpadModal open={scratchOpen} onClose={() => setScratchOpen(false)} />
      <InboxManualModal
        open={manualOpen}
        onClose={() => setManualOpen(false)}
        onCreated={(tid) => {
          setSelectedId(tid)
          setStatusFilter('open')
          setMobilePane('chat')
        }}
      />
      <InboxImageLightbox imageUrl={zoomImgUrl} onClose={() => setZoomImgUrl(null)} />
      <ConfirmDialog
        open={disconnectOpen}
        title="中斷 Gmail 連線並切換帳號？"
        description="系統會移除目前儲存的 Gmail 授權並清除已同步的舊電郵對話，之後可重新連結正確的客服帳號。"
        confirmLabel="確認切換"
        tone="danger"
        isPending={disconnectGmailMut.isPending}
        onConfirm={() => disconnectGmailMut.mutate()}
        onCancel={() => setDisconnectOpen(false)}
      />

      {dismissOpen && activeThread && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/45 backdrop-blur-[2px] p-4"
          onClick={() => !dismissThreadMut.isPending && setDismissOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            className="w-full max-w-md rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-2xl space-y-4 animate-[fadeIn_140ms_ease-out]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="space-y-1.5">
              <h3 className="text-sm font-bold text-stone-900">標記為非客人郵件？</h3>
              <p className="text-xs text-stone-600 leading-relaxed">
                寄件人：
                <span className="font-semibold text-stone-800">
                  {activeThread.customer_email || activeThread.customer_name}
                </span>
                。選擇「永久封鎖」後，系統會一併清理此寄件人／網域的未回覆系統郵件，日後同步也會自動略過。
              </p>
            </div>
            <div className="flex flex-col sm:flex-row sm:justify-end gap-2 pt-1">
              <button
                type="button"
                disabled={dismissThreadMut.isPending}
                onClick={() => setDismissOpen(false)}
                className="rounded-xl border border-[#E7E1D8] bg-white px-3.5 py-2 text-xs font-semibold text-stone-600 hover:bg-[#FAF8F5] disabled:opacity-50"
              >
                取消
              </button>
              <button
                type="button"
                disabled={dismissThreadMut.isPending}
                onClick={() => dismissThreadMut.mutate('dismiss_only')}
                className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3.5 py-2 text-xs font-semibold text-stone-800 hover:bg-[#F2EADF] disabled:opacity-50"
              >
                僅移除此封
              </button>
              <button
                type="button"
                disabled={dismissThreadMut.isPending}
                onClick={() => dismissThreadMut.mutate('domain')}
                className="rounded-xl bg-rose-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
              >
                {dismissThreadMut.isPending ? '處理中…' : '移除並永久封鎖寄件人'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
