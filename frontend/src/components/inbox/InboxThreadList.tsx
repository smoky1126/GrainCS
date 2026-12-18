import { ArrowDownWideNarrow, ArrowUpNarrowWide, CreditCard, MessageCircle, Search, Sparkles, X } from 'lucide-react'
import { EmptyState } from '../ui'
import type { InboxThread, InboxThreadsResponse } from '../../types'
import { CHANNEL_BADGE, formatShortTimestamp } from './constants'

interface InboxThreadListProps {
  listData?: InboxThreadsResponse
  isLoading: boolean
  activeThreadId: number | null
  searchQ: string
  statusFilter: string
  channelFilter: string
  proofOnly: boolean
  sortOrder: 'desc' | 'asc'
  onSearchChange: (v: string) => void
  onStatusChange: (v: string) => void
  onChannelChange: (v: string) => void
  onToggleProofOnly: () => void
  onToggleSortOrder: () => void
  onSelectThread: (thread: InboxThread) => void
}

export function InboxThreadList({
  listData,
  isLoading,
  activeThreadId,
  searchQ,
  statusFilter,
  channelFilter,
  proofOnly,
  sortOrder,
  onSearchChange,
  onStatusChange,
  onChannelChange,
  onToggleProofOnly,
  onToggleSortOrder,
  onSelectThread,
}: InboxThreadListProps) {
  return (
    <section className="rounded-2xl border border-[#E7E1D8] bg-white flex flex-col overflow-hidden h-full min-h-0 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
      {/* Search & Filter Header */}
      <div className="p-3 border-b border-[#E7E1D8] space-y-2.5 bg-[#FAF8F5]/75 shrink-0">
        <div className="relative">
          <Search className="pointer-events-none h-3.5 w-3.5 text-stone-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            value={searchQ}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="搜尋客人、電話、電郵、主旨…"
            className="w-full rounded-xl border border-[#E7E1D8] bg-white pl-8 pr-7 py-1.5 text-xs text-stone-800 placeholder:text-stone-400 focus:outline-none focus:border-amber-500"
          />
          {searchQ && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              aria-label="清除搜尋"
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-stone-400 hover:text-stone-700"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1">
          {[
            { id: 'open', label: `未回覆 (${listData?.counts.open ?? 0})` },
            { id: 'pending', label: `跟進中 (${listData?.counts.pending ?? 0})` },
            { id: 'resolved', label: `已解決 (${listData?.counts.resolved ?? 0})` },
            { id: 'all', label: `全部 (${listData?.counts.all ?? 0})` },
          ].map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => onStatusChange(s.id)}
              className={`rounded-lg px-2 py-1 text-[11px] font-semibold transition-colors tabular-nums ${
                statusFilter === s.id
                  ? 'bg-stone-900 text-white'
                  : 'bg-white border border-[#E7E1D8] text-stone-600 hover:bg-[#F5F0E8]'
              }`}
            >
              {s.label}
            </button>
          ))}
          <button
            type="button"
            onClick={onToggleSortOrder}
            title={sortOrder === 'desc' ? '目前：最新日期優先（點擊切換最舊優先）' : '目前：最舊日期優先（點擊切換最新優先）'}
            className="ml-auto inline-flex items-center gap-1 rounded-lg border border-[#E7E1D8] bg-white px-2 py-1 text-[11px] font-semibold text-stone-600 hover:bg-[#F5F0E8] transition-colors"
          >
            {sortOrder === 'desc' ? (
              <>
                <ArrowDownWideNarrow className="h-3 w-3 text-amber-700" />
                最新
              </>
            ) : (
              <>
                <ArrowUpNarrowWide className="h-3 w-3 text-amber-700" />
                最舊
              </>
            )}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1">
          {['all', 'whatsapp', 'gmail', 'instagram', 'messenger'].map((ch) => (
            <button
              key={ch}
              type="button"
              onClick={() => onChannelChange(ch)}
              className={`rounded-md px-2 py-0.5 text-[10px] font-bold transition-colors ${
                channelFilter === ch
                  ? 'bg-[#F2EADF] text-stone-900'
                  : 'text-stone-500 hover:bg-stone-100'
              }`}
            >
              {ch === 'all' ? '全渠道' : CHANNEL_BADGE[ch]?.label || ch}
            </button>
          ))}
          <button
            type="button"
            onClick={onToggleProofOnly}
            className={`ml-auto inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-bold transition-colors tabular-nums ${
              proofOnly
                ? 'border-amber-500 bg-amber-100 text-amber-950'
                : 'border-[#E7E1D8] bg-white text-stone-600 hover:bg-[#FAF8F5]'
            }`}
          >
            <CreditCard className="h-3 w-3" />
            入數 ({listData?.counts.payment_proof ?? 0})
          </button>
        </div>
      </div>

      {/* Scrollable Thread List */}
      <div className="flex-1 min-h-0 overflow-y-auto divide-y divide-[#E7E1D8]/60">
        {isLoading ? (
          <div className="p-3 space-y-2.5">
            {[1, 2, 3, 4].map((n) => (
              <div key={n} className="h-20 rounded-xl bg-[#FAF8F5] animate-pulse" />
            ))}
          </div>
        ) : !listData?.threads.length ? (
          <div className="p-4">
            <EmptyState
              icon={<MessageCircle className="h-5 w-5" />}
              title="暫無符合條件的查詢"
              description="可按「同步郵件」更新客服信箱，或按「快速 AI 草稿」處理 WhatsApp 訊息。"
              className="border-0 bg-transparent py-10"
            />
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
                onClick={() => onSelectThread(t)}
                className={`relative w-full text-left px-3.5 py-3 transition-colors ${
                  active ? 'bg-[#F2EADF]/90' : 'hover:bg-[#FAF8F5]'
                }`}
              >
                {active && (
                  <span className="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-full bg-amber-700" />
                )}
                <div className="flex items-center justify-between gap-1.5 mb-1">
                  <div className="flex items-center gap-1 min-w-0">
                    <span className={`rounded-md border px-1.5 py-0.2 text-[10px] font-bold shrink-0 ${badge.cls}`}>
                      {badge.label}
                    </span>
                    {t.mailbox_tag && t.mailbox_tag.toLowerCase() !== t.channel.toLowerCase() && (
                      <span className="rounded-md bg-stone-100 px-1.5 py-0.2 text-[10px] font-semibold text-stone-600 truncate">
                        {t.mailbox_tag}
                      </span>
                    )}
                    {t.is_payment_proof && (
                      <span className="inline-flex items-center gap-0.5 rounded-md bg-amber-100 px-1.5 py-0.2 text-[10px] font-bold text-amber-900 shrink-0">
                        <CreditCard className="h-2.5 w-2.5" />
                        入數
                      </span>
                    )}
                    {t.ai_draft && t.status === 'open' && (
                      <span className="inline-flex items-center gap-0.5 rounded-md bg-amber-50 border border-amber-200 px-1.5 py-0.2 text-[10px] font-bold text-amber-800 shrink-0">
                        <Sparkles className="h-2.5 w-2.5" />
                        草稿備妥
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <span className="text-[10px] text-stone-400 tabular-nums">
                      {formatShortTimestamp(t.last_message_at)}
                    </span>
                    {t.unread_count > 0 && (
                      <span className="h-2 w-2 rounded-full bg-amber-700 shrink-0" />
                    )}
                  </div>
                </div>
                <div className="flex items-baseline gap-1.5 min-w-0">
                  <span className="font-bold text-xs text-stone-900 truncate">{t.customer_name}</span>
                  {t.customer_phone && t.customer_name !== t.customer_phone && (
                    <span className="text-[10px] text-stone-400 tabular-nums shrink-0">{t.customer_phone}</span>
                  )}
                </div>
                {t.subject && (
                  <div className="text-[11px] font-semibold text-stone-700 truncate mt-0.5">{t.subject}</div>
                )}
                <div className="text-[11px] text-stone-500 line-clamp-2 mt-0.5 leading-snug">
                  {t.last_message_preview}
                </div>
              </button>
            )
          })
        )}
      </div>
    </section>
  )
}
