import { useState } from 'react'
import {
  ArrowLeft,
  Ban,
  Copy,
  CreditCard,
  ExternalLink,
  Film,
  Loader2,
  Mic,
  Paperclip,
  Send,
  Sparkles,
  X,
} from 'lucide-react'
import type {
  InboxAttachment,
  InboxMessage,
  InboxThread,
  KbEntry,
} from '../../types'
import { TONE_OPTIONS } from './constants'

interface InboxConversationProps {
  thread?: InboxThread
  messages: InboxMessage[]
  isLoadingDetail: boolean
  geminiReady: boolean
  kbEntries: KbEntry[]
  replyText: string
  aiExtraNote: string
  aiBanner: string
  resolveAfterSend: boolean
  saveAsStyle: boolean
  isGeneratingAi: boolean
  isSendingReply: boolean
  analyzingAttKey: string | null
  proofAnalysis: Record<string, unknown> | null
  onBackToList?: () => void
  onReplyTextChange: (v: string) => void
  onAiExtraNoteChange: (v: string) => void
  onDismissAiBanner: () => void
  onToggleResolveAfterSend: (v: boolean) => void
  onToggleSaveAsStyle: (v: boolean) => void
  onGenerateDraft: (tone: string) => void
  onSendReply: () => void
  onCopyReply: (text: string) => void
  onPatchThread: (payload: { status?: string; is_payment_proof?: boolean }) => void
  onRequestDismissThread: () => void
  onAnalyzeAttachment: (att: InboxAttachment, key: string) => void
  onDismissProofAnalysis: () => void
  onZoomImage: (url: string) => void
  onOpenScratchpad: () => void
  onOpenKb: () => void
}

export function InboxConversation({
  thread,
  messages,
  isLoadingDetail,
  geminiReady,
  kbEntries,
  replyText,
  aiExtraNote,
  aiBanner,
  resolveAfterSend,
  saveAsStyle,
  isGeneratingAi,
  isSendingReply,
  analyzingAttKey,
  proofAnalysis,
  onBackToList,
  onReplyTextChange,
  onAiExtraNoteChange,
  onDismissAiBanner,
  onToggleResolveAfterSend,
  onToggleSaveAsStyle,
  onGenerateDraft,
  onSendReply,
  onCopyReply,
  onPatchThread,
  onRequestDismissThread,
  onAnalyzeAttachment,
  onDismissProofAnalysis,
  onZoomImage,
  onOpenScratchpad,
  onOpenKb,
}: InboxConversationProps) {
  const [failedMediaKeys, setFailedMediaKeys] = useState<Record<string, boolean>>({})

  if (!thread) {
    return (
      <section className="rounded-2xl border border-[#E7E1D8] bg-white flex flex-col items-center justify-center p-8 text-center h-full min-h-[420px] shadow-[0_1px_2px_rgba(28,25,23,0.03)] space-y-3">
        <div className="h-12 w-12 rounded-2xl bg-[#F5F0E8] text-amber-800 flex items-center justify-center">
          <Sparkles className="h-6 w-6" />
        </div>
        <h2 className="text-sm sm:text-base font-bold text-stone-900">
          選擇左側對話，或立即使用「快速 AI 草稿」
        </h2>
        <p className="text-xs text-stone-500 max-w-md leading-relaxed">
          點開任何客人電郵或訊息後，右側會自動配對客人的 Shopify 實時訂單，下方可一鍵生成廣東話或英文回覆草稿。
        </p>
        <div className="flex flex-wrap justify-center gap-2 pt-1">
          <button
            type="button"
            onClick={onOpenScratchpad}
            className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-800 shadow-xs transition-colors"
          >
            <Sparkles className="h-3.5 w-3.5" />
            開啟快速 AI 草稿
          </button>
          <button
            type="button"
            onClick={onOpenKb}
            className="rounded-xl border border-[#E7E1D8] bg-white px-4 py-2 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] transition-colors"
          >
            管理知識庫與產品
          </button>
        </div>
      </section>
    )
  }

  return (
    <section className="rounded-2xl border border-[#E7E1D8] bg-white flex flex-col overflow-hidden h-full min-h-0 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
      {/* Thread Header */}
      <div className="px-4 py-3 border-b border-[#E7E1D8] bg-[#FAF8F5]/75 flex flex-wrap items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          {onBackToList && (
            <button
              type="button"
              onClick={onBackToList}
              className="lg:hidden rounded-lg p-1.5 text-stone-500 hover:bg-white hover:text-stone-900"
              aria-label="返回對話列表"
            >
              <ArrowLeft className="h-4 w-4" />
            </button>
          )}
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <h2 className="text-sm font-bold text-stone-900 truncate">{thread.customer_name}</h2>
              {thread.is_payment_proof && (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 border border-amber-300 px-2 py-0.5 text-[10px] font-bold text-amber-900">
                  <CreditCard className="h-2.5 w-2.5" />
                  付款證明
                </span>
              )}
              {!thread.within_24h && thread.channel !== 'gmail' && (
                <span className="rounded-full bg-rose-50 border border-rose-200 px-2 py-0.5 text-[10px] font-semibold text-rose-700">
                  超過 24 小時，請於手機 App 回覆
                </span>
              )}
            </div>
            <div className="text-[11px] text-stone-500 truncate mt-0.5">
              {thread.subject || '無主旨'} ·{' '}
              {thread.customer_email || thread.customer_phone || thread.customer_handle}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={onRequestDismissThread}
            title="標記為非客人 / 系統郵件並移除"
            className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1 text-[11px] font-semibold text-stone-500 hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700 transition-colors"
          >
            <Ban className="h-3 w-3" />
            非客人
          </button>
          <button
            type="button"
            onClick={() => onPatchThread({ is_payment_proof: !thread.is_payment_proof })}
            className={`inline-flex items-center gap-1 rounded-xl border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
              thread.is_payment_proof
                ? 'border-amber-400 bg-amber-50 text-amber-900'
                : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
            }`}
          >
            <CreditCard className="h-3 w-3" />
            入數標記
          </button>
          <select
            value={thread.status}
            onChange={(e) => onPatchThread({ status: e.target.value })}
            className="rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1 text-[11px] font-semibold text-stone-800 focus:border-amber-500 focus:outline-none"
          >
            <option value="open">未回覆</option>
            <option value="pending">跟進中</option>
            <option value="resolved">已解決</option>
          </select>
        </div>
      </div>

      {/* Scrollable Message Thread */}
      <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-5 space-y-3 bg-[#FAF8F5]/45">
        {isLoadingDetail && !messages.length ? (
          <div className="flex items-center justify-center gap-2 py-12 text-xs text-stone-400">
            <Loader2 className="h-4 w-4 animate-spin text-amber-700" />
            載入訊息中…
          </div>
        ) : (
          messages.map((m) => (
            <div
              key={m.id}
              className={`flex flex-col ${m.direction === 'out' ? 'items-end' : 'items-start'}`}
            >
              <div
                className={`max-w-[90%] sm:max-w-[85%] rounded-2xl px-4 py-3 text-xs leading-relaxed whitespace-pre-wrap shadow-2xs ${
                  m.direction === 'out'
                    ? 'bg-[#F2EADF] text-stone-900 border border-amber-200/80'
                    : 'bg-white text-stone-800 border border-[#E7E1D8]'
                }`}
              >
                <div className="flex items-center justify-between gap-4 text-[10px] text-stone-400 mb-1">
                  <span className="font-semibold text-stone-600">
                    {m.sender_name || (m.direction === 'out' ? 'CS' : '客人')}
                  </span>
                  <span className="tabular-nums">{m.created_at.replace('T', ' ').slice(0, 16)}</span>
                </div>
                <div className="break-words">{m.body_text}</div>

                {/* Inline Attachments (Photos, Voice Notes, Videos & Documents) */}
                {m.attachments.length > 0 && (
                  <div className="mt-2.5 space-y-2 border-t border-[#E7E1D8]/70 pt-2">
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
                        mimeLower.startsWith('video/') || /\.(mp4|mov|3gp)$/.test(fnameLower)
                      const attKey = `${m.id}-${idx}`
                      const isAnalyzing = analyzingAttKey === attKey
                      const isExpired = Boolean(att.expired) || Boolean(failedMediaKeys[attKey])
                      const proxyUrl = isExpired
                        ? ''
                        : att.message_id && att.attachment_id
                          ? `/api/inbox/attachments/${encodeURIComponent(att.message_id)}/${encodeURIComponent(
                              att.attachment_id,
                            )}?mime_type=${encodeURIComponent(att.mime_type)}`
                          : att.cached_file
                            ? `/api/inbox/media/${encodeURIComponent(att.cached_file)}`
                            : att.url?.startsWith('/api/')
                              ? att.url
                              : att.url?.startsWith('http')
                                ? `/api/inbox/messages/${m.id}/attachments/${idx}`
                                : ''
                      const canAnalyze =
                        isImg &&
                        !isExpired &&
                        geminiReady &&
                        Boolean(att.cached_file || (att.message_id && att.attachment_id))
                      return (
                        <div
                          key={idx}
                          className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] p-2 space-y-1.5"
                        >
                          <div className="flex items-center justify-between gap-2 text-[11px]">
                            <span className="inline-flex items-center gap-1 font-semibold text-stone-700 truncate">
                              {isAudio ? (
                                <Mic className="h-3 w-3 text-emerald-700 shrink-0" />
                              ) : isVideo ? (
                                <Film className="h-3 w-3 text-amber-700 shrink-0" />
                              ) : (
                                <Paperclip className="h-3 w-3 text-amber-700 shrink-0" />
                              )}
                              <span className="truncate">
                                {isAudio ? '語音訊息' : att.filename}
                              </span>
                            </span>
                            <div className="flex items-center gap-1.5 shrink-0">
                              {canAnalyze && (
                                <button
                                  type="button"
                                  disabled={Boolean(analyzingAttKey)}
                                  onClick={() => onAnalyzeAttachment(att, attKey)}
                                  className="inline-flex items-center gap-1 rounded-lg bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900 hover:bg-amber-200 disabled:opacity-50"
                                >
                                  {isAnalyzing ? (
                                    <Loader2 className="h-2.5 w-2.5 animate-spin" />
                                  ) : (
                                    <Sparkles className="h-2.5 w-2.5" />
                                  )}
                                  {isAnalyzing ? '識別中…' : 'AI 讀金額'}
                                </button>
                              )}
                              {proxyUrl && (
                                <a
                                  href={proxyUrl}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="text-amber-800 hover:underline inline-flex items-center gap-0.5 font-medium"
                                >
                                  開啟 <ExternalLink className="h-2.5 w-2.5" />
                                </a>
                              )}
                            </div>
                          </div>
                          {isExpired ? (
                            <div className="rounded-lg bg-stone-100 border border-stone-200 px-2.5 py-1.5 text-[10.5px] text-stone-500">
                              此舊媒體連結已過期，請於 WhatsApp 手機 App 查看（新收到的圖片與語音已自動永久保存）
                            </div>
                          ) : isImg && proxyUrl ? (
                            <img
                              src={proxyUrl}
                              alt={att.filename}
                              loading="lazy"
                              onClick={() => onZoomImage(proxyUrl)}
                              onError={() =>
                                setFailedMediaKeys((prev) => ({ ...prev, [attKey]: true }))
                              }
                              className="max-h-56 rounded-lg border border-[#E7E1D8] cursor-zoom-in object-contain bg-white"
                            />
                          ) : isAudio && proxyUrl ? (
                            <audio
                              controls
                              preload="metadata"
                              src={proxyUrl}
                              onError={() =>
                                setFailedMediaKeys((prev) => ({ ...prev, [attKey]: true }))
                              }
                              className="w-full min-w-[220px] h-9"
                            />
                          ) : isVideo && proxyUrl ? (
                            <video
                              controls
                              preload="metadata"
                              src={proxyUrl}
                              onError={() =>
                                setFailedMediaKeys((prev) => ({ ...prev, [attKey]: true }))
                              }
                              className="max-h-56 w-full rounded-lg border border-[#E7E1D8] bg-black"
                            />
                          ) : null}
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </div>
          ))
        )}

        {/* Dismissible Vision OCR Result Card */}
        {proofAnalysis && (
          <div className="rounded-2xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-bold">
                <Sparkles className="h-3.5 w-3.5 text-amber-700" />
                AI 入數紙識別結果
              </span>
              <button
                type="button"
                onClick={onDismissProofAnalysis}
                className="rounded p-0.5 text-amber-700 hover:bg-amber-100"
                aria-label="關閉識別結果"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-1.5 text-[11px] tabular-nums">
              <div>方式：{String(proofAnalysis.method || '—')}</div>
              <div className="font-bold">金額：HK$ {String(proofAnalysis.amount_hkd || '—')}</div>
              <div>日期：{String(proofAnalysis.date || '—')}</div>
              <div>參考編號：{String(proofAnalysis.reference || '—')}</div>
            </div>
          </div>
        )}
      </div>

      {/* Compact AI Co-Pilot & Reply Composer */}
      <div className="border-t border-[#E7E1D8] bg-white p-3.5 space-y-2 shrink-0">
        {/* Tone Presets + Quick Reply Insert */}
        <div className="flex flex-wrap items-center gap-1.5">
          {TONE_OPTIONS.map((tb) => {
            const Icon = tb.icon
            return (
              <button
                key={tb.id}
                type="button"
                disabled={isGeneratingAi}
                onClick={() => onGenerateDraft(tb.id)}
                className="inline-flex items-center gap-1 rounded-full border border-amber-200/90 bg-amber-50/60 px-2.5 py-1 text-[11px] font-semibold text-amber-900 hover:bg-amber-100/80 disabled:opacity-40 transition-colors"
              >
                <Icon className="h-3 w-3 text-amber-700" />
                {tb.label}
              </button>
            )
          })}

          {kbEntries.length > 0 && (
            <select
              defaultValue=""
              onChange={(e) => {
                const chosen = kbEntries.find((k) => String(k.id) === e.target.value)
                if (chosen) {
                  const text = chosen.content_zh || chosen.content_en
                  onReplyTextChange(replyText ? `${replyText}\n\n${text}` : text)
                }
                e.target.value = ''
              }}
              className="ml-auto rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-2.5 py-1 text-[11px] font-semibold text-stone-700 max-w-[165px] focus:border-amber-500 focus:outline-none"
            >
              <option value="">＋ 插入快捷回覆…</option>
              {kbEntries.slice(0, 30).map((k) => (
                <option key={k.id} value={k.id}>
                  [{k.category}] {k.title}
                </option>
              ))}
            </select>
          )}
        </div>

        {/* Optional AI Steering Note */}
        <input
          value={aiExtraNote}
          onChange={(e) => onAiExtraNoteChange(e.target.value)}
          placeholder="給 AI 的補充指示（選填，例：提醒客人最少訂 10 個、用書面語、請客人提供電話）"
          className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/70 px-3 py-1.5 text-[11px] text-stone-800 placeholder:text-stone-400 focus:bg-white focus:border-amber-500 focus:outline-none"
        />

        {aiBanner && (
          <div className="flex items-center justify-between gap-2 rounded-xl bg-amber-50/75 border border-amber-200/80 px-3 py-1.5 text-[11px] text-amber-950">
            <span className="inline-flex items-center gap-1.5 min-w-0">
              <Sparkles className="h-3 w-3 text-amber-700 shrink-0" />
              <span className="truncate">{aiBanner}</span>
            </span>
            <button
              type="button"
              onClick={onDismissAiBanner}
              className="text-amber-700 hover:text-amber-950 shrink-0"
              aria-label="關閉提示"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )}

        {/* Composer Textarea (Ctrl+Enter / Cmd+Enter sends) */}
        <textarea
          rows={3}
          value={replyText}
          onChange={(e) => onReplyTextChange(e.target.value)}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && replyText.trim() && !isSendingReply) {
              e.preventDefault()
              onSendReply()
            }
          }}
          placeholder="輸入回覆，或按上方按鈕一鍵草擬（Ctrl+Enter 快速傳送）…"
          className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/60 px-3.5 py-2.5 text-xs text-stone-900 placeholder:text-stone-400 focus:bg-white focus:border-amber-500 focus:outline-none resize-y"
        />

        {/* Bottom Action Row */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-1.5 text-xs text-stone-600 cursor-pointer">
              <input
                type="checkbox"
                checked={resolveAfterSend}
                onChange={(e) => onToggleResolveAfterSend(e.target.checked)}
                className="accent-amber-700"
              />
              回覆後標記已解決
            </label>
            <label className="inline-flex items-center gap-1.5 text-xs text-amber-800 font-medium cursor-pointer">
              <input
                type="checkbox"
                checked={saveAsStyle}
                onChange={(e) => onToggleSaveAsStyle(e.target.checked)}
                className="accent-amber-700"
              />
              存為公司 AI 語氣範本
            </label>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!replyText.trim()}
              onClick={() => onCopyReply(replyText)}
              className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 hover:bg-[#FAF8F5] disabled:opacity-40 transition-colors"
            >
              <Copy className="h-3.5 w-3.5" />
              複製
            </button>
            <button
              type="button"
              disabled={!replyText.trim() || isSendingReply}
              onClick={onSendReply}
              className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-40 shadow-xs transition-colors"
            >
              {isSendingReply ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Send className="h-3.5 w-3.5" />
              )}
              {isSendingReply ? '傳送中…' : '傳送 / 儲存回覆'}
            </button>
          </div>
        </div>
      </div>
    </section>
  )
}
