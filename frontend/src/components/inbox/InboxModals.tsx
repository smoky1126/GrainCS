import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Copy, Loader2, Sparkles, X } from 'lucide-react'
import { api } from '../../api'
import { useToast } from '../ui'
import { TONE_OPTIONS } from './constants'

/* ---------- Quick AI Scratchpad Modal ---------- */
interface ScratchpadModalProps {
  open: boolean
  onClose: () => void
}

export function InboxScratchpadModal({ open, onClose }: ScratchpadModalProps) {
  const toast = useToast()
  const [spText, setSpText] = useState('')
  const [spPhone, setSpPhone] = useState('')
  const [spTone, setSpTone] = useState('standard')
  const [spExtraNote, setSpExtraNote] = useState('')
  const [spDraft, setSpDraft] = useState('')
  const [spOrders, setSpOrders] = useState<
    { order_name: string; pickup_date: string; shop_label: string; payment_status: string }[]
  >([])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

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
    onError: (err) => toast.error(`生成草稿失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/40 backdrop-blur-[2px] p-4 animate-fade-in"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="快速 AI 回覆草稿"
        className="w-full max-w-2xl rounded-2xl border border-[#E7E1D8] bg-white p-5 sm:p-6 shadow-2xl space-y-4 animate-scale-in max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-base font-bold text-stone-900 flex items-center gap-1.5">
              <Sparkles className="h-4 w-4 text-amber-700" />
              快速 AI 回覆草稿（貼上 WhatsApp / IG 客人查詢）
            </h3>
            <p className="text-xs text-stone-500 mt-0.5">
              自動配對客人電話或訂單編號，並結合產品目錄與快捷回覆生成草稿
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="關閉 (Esc)"
            className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <input
            value={spPhone}
            onChange={(e) => setSpPhone(e.target.value)}
            placeholder="客人電話（選填，例：91234567，自動配對訂單）"
            className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
          />
          <select
            value={spTone}
            onChange={(e) => setSpTone(e.target.value)}
            className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs font-semibold text-stone-800 focus:bg-white focus:border-amber-500 focus:outline-none"
          >
            {TONE_OPTIONS.map((t) => (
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
          className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] p-3 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
        />

        <input
          value={spExtraNote}
          onChange={(e) => setSpExtraNote(e.target.value)}
          placeholder="給 AI 的補充指示（選填，例：講明最少訂 10 個、須提早兩日落單、用書面語）"
          className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs text-stone-800 focus:bg-white focus:border-amber-500 focus:outline-none"
        />

        <div className="flex justify-end">
          <button
            type="button"
            disabled={!spText.trim() || scratchMut.isPending}
            onClick={() => scratchMut.mutate()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-40 shadow-xs transition-colors"
          >
            {scratchMut.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
            {scratchMut.isPending ? '生成中…' : '立即生成草稿'}
          </button>
        </div>

        {spOrders.length > 0 && (
          <div className="rounded-xl bg-[#FAF8F5] border border-[#E7E1D8] px-3 py-2 text-[11px] text-stone-700">
            <span className="font-semibold">已配對訂單：</span>
            {spOrders
              .map((o) => `${o.order_name} (${o.pickup_date || '無日期'} ${o.shop_label} · ${o.payment_status})`)
              .join(' / ')}
          </div>
        )}

        {spDraft && (
          <div className="space-y-2.5 pt-1 border-t border-[#E7E1D8]/80">
            <textarea
              rows={5}
              value={spDraft}
              onChange={(e) => setSpDraft(e.target.value)}
              className="w-full rounded-xl border border-amber-300 bg-amber-50/40 p-3 text-xs text-stone-900 focus:bg-white focus:outline-none"
            />
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard?.writeText(spDraft)
                  toast.success('已複製草稿，可直接貼上 WhatsApp / IG')
                }}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-800 shadow-xs"
              >
                <Copy className="h-3.5 w-3.5" />
                一鍵複製回覆
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

/* ---------- Manual Inquiry Modal ---------- */
interface ManualModalProps {
  open: boolean
  onClose: () => void
  onCreated: (threadId: number) => void
}

export function InboxManualModal({ open, onClose, onCreated }: ManualModalProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const [mChannel, setMChannel] = useState('whatsapp')
  const [mName, setMName] = useState('')
  const [mPhone, setMPhone] = useState('')
  const [mEmail, setMEmail] = useState('')
  const [mBody, setMBody] = useState('')

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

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
      setMName('')
      setMPhone('')
      setMEmail('')
      setMBody('')
      qc.invalidateQueries({ queryKey: ['inbox-threads'] })
      toast.success('已新增客人查詢對話')
      onCreated(res.thread_id)
      onClose()
    },
    onError: (err) => toast.error(`建立失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/40 backdrop-blur-[2px] p-4 animate-fade-in"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="手動記錄客人查詢"
        className="w-full max-w-lg rounded-2xl border border-[#E7E1D8] bg-white p-5 sm:p-6 shadow-2xl space-y-3.5 animate-scale-in"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <h3 className="text-base font-bold text-stone-900">手動記錄客人查詢</h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="關閉 (Esc)"
            className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          <select
            value={mChannel}
            onChange={(e) => setMChannel(e.target.value)}
            className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs font-semibold text-stone-800 focus:bg-white focus:border-amber-500 focus:outline-none"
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
            className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
          />
          <input
            value={mPhone}
            onChange={(e) => setMPhone(e.target.value)}
            placeholder="電話（例：91234567）"
            className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
          />
          <input
            value={mEmail}
            onChange={(e) => setMEmail(e.target.value)}
            placeholder="電郵（選填）"
            className="rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
          />
        </div>

        <textarea
          rows={4}
          value={mBody}
          onChange={(e) => setMBody(e.target.value)}
          placeholder="輸入客人查詢內容（如有訂單編號如 #15820 會自動配對）"
          className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] p-3 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
        />

        <div className="flex justify-end gap-2 pt-1">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-[#E7E1D8] bg-white px-4 py-2 text-xs font-semibold text-stone-600 hover:bg-[#FAF8F5]"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!mBody.trim() || manualMut.isPending}
            onClick={() => manualMut.mutate()}
            className="rounded-xl bg-amber-700 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-40 shadow-xs"
          >
            {manualMut.isPending ? '建立中…' : '建立對話'}
          </button>
        </div>
      </div>
    </div>
  )
}

/* ---------- Fullscreen Payment Proof Image Lightbox ---------- */
interface ImageLightboxProps {
  imageUrl: string | null
  onClose: () => void
}

export function InboxImageLightbox({ imageUrl, onClose }: ImageLightboxProps) {
  useEffect(() => {
    if (!imageUrl) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [imageUrl, onClose])

  if (!imageUrl) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-stone-950/80 p-6 animate-fade-in"
      onClick={onClose}
    >
      <button
        type="button"
        onClick={onClose}
        aria-label="關閉預覽 (Esc)"
        className="fixed top-4 right-4 rounded-xl bg-white/15 p-2 text-white hover:bg-white/25 transition-colors"
      >
        <X className="h-5 w-5" />
      </button>
      <img
        src={imageUrl}
        alt="付款證明預覽"
        onClick={(e) => e.stopPropagation()}
        className="max-h-[90vh] max-w-[90vw] rounded-2xl shadow-2xl object-contain"
      />
    </div>
  )
}
