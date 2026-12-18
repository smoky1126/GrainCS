import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  RefreshCw,
  ShoppingBag,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import { api } from '../../api'
import { EmptyState, useToast } from '../ui'
import type { InboxMetaResponse } from '../../types'

interface InboxKbDrawerProps {
  open: boolean
  meta?: InboxMetaResponse
  onClose: () => void
}

export function InboxKbDrawer({ open, meta, onClose }: InboxKbDrawerProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const [kbTab, setKbTab] = useState<'kb' | 'products' | 'style'>('kb')
  const [kbSearch, setKbSearch] = useState('')
  const [kbTitle, setKbTitle] = useState('')
  const [kbCat, setKbCat] = useState('常見問題')
  const [kbZh, setKbZh] = useState('')
  const [kbEn, setKbEn] = useState('')
  const [prodSearch, setProdSearch] = useState('')
  const [styleChannelFilter, setStyleChannelFilter] = useState<'all' | 'whatsapp' | 'gmail'>('all')
  const [styleChannel, setStyleChannel] = useState<'whatsapp' | 'gmail'>('whatsapp')
  const [gmailSenderFilter, setGmailSenderFilter] = useState(() => {
    try {
      return localStorage.getItem('graincs_gmail_style_sender') || ''
    } catch {
      return ''
    }
  })
  const [styleSnippet, setStyleSnippet] = useState('')
  const [styleReply, setStyleReply] = useState('')
  const [styleStaff, setStyleStaff] = useState('')

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const { data: kbData } = useQuery({
    queryKey: ['inbox-kb', kbSearch],
    queryFn: () => api.listKbEntries(kbSearch),
    enabled: open && kbTab === 'kb',
  })

  const { data: prodData } = useQuery({
    queryKey: ['inbox-products', prodSearch],
    queryFn: () => api.listShopifyProducts(prodSearch),
    enabled: open && kbTab === 'products',
  })

  const { data: styleData } = useQuery({
    queryKey: ['inbox-styles', styleChannelFilter],
    queryFn: () => api.listStyleSamples(styleChannelFilter),
    enabled: open && kbTab === 'style',
  })

  const syncKbMut = useMutation({
    mutationFn: api.syncKbSheet,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-kb'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.success(`已同步 CS Quick Reply 試算表：共 ${res.synced} 條範本`)
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  })

  const syncProdMut = useMutation({
    mutationFn: api.syncShopifyProducts,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-products'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.success(`已同步 Shopify 產品目錄：共 ${res.synced} 項產品`)
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  })

  const importCatalogMut = useMutation({
    mutationFn: api.importProductCatalog,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-products'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.success(`已從「${res.filename}」匯入 ${res.imported} 項產品至 AI 產品目錄！`)
    },
    onError: (err) => toast.error(`匯入產品目錄失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const delProdMut = useMutation({
    mutationFn: api.deleteProduct,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inbox-products'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.info('已移除產品目錄項目')
    },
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
      toast.success('已新增知識庫條目')
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  })

  const delKbMut = useMutation({
    mutationFn: api.deleteKbEntry,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inbox-kb'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.info('已移除知識庫條目')
    },
  })

  const addStyleMut = useMutation({
    mutationFn: () =>
      api.addStyleSample({
        channel: styleChannel,
        customer_snippet: styleSnippet,
        staff_reply: styleReply,
        staff_name: styleStaff || 'CS',
      }),
    onSuccess: () => {
      setStyleSnippet('')
      setStyleReply('')
      setStyleStaff('')
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.success(`已新增 ${styleChannel === 'whatsapp' ? 'WhatsApp' : 'Gmail'} 客服語氣範本`)
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  })

  const delStyleMut = useMutation({
    mutationFn: api.deleteStyleSample,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.info('已移除語氣範本')
    },
  })

  const learnStyleMut = useMutation({
    mutationFn: () => {
      try {
        localStorage.setItem('graincs_gmail_style_sender', gmailSenderFilter.trim())
      } catch {
        // ignore storage errors
      }
      return api.learnGmailStyle(gmailSenderFilter)
    },
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      const who = res.sender_filter ? `「${res.sender_filter}」的` : ''
      if (res.learned > 0) {
        toast.success(`已從 Gmail 掃描 ${res.scanned ?? res.learned} 封郵件，精選 ${res.learned} 條${who}真實客服回覆`)
      } else {
        toast.info(`掃描了 ${res.scanned ?? 0} 封郵件但未找到符合「${res.sender_filter || '寄件人'}」的外發客人回覆，請確認姓名或電郵拼寫`)
      }
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  })

  const learnWaStyleMut = useMutation({
    mutationFn: api.learnWhatsappStyle,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      const curated = res.ai_curated ? '（已由 AI 剔除內部／分店對話）' : ''
      toast.success(
        `已掃描 ${res.scanned_messages ?? res.scanned_threads} 條真實客人訊息，精選出 ${res.learned} 條 WhatsApp 客服語氣範本${curated}，略過 ${res.skipped_internal ?? 0} 條內部對話`,
      )
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  })

  const importMboxMut = useMutation({
    mutationFn: api.importStyleMbox,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['inbox-styles'] })
      qc.invalidateQueries({ queryKey: ['inbox-meta'] })
      toast.success(`已從 Google Groups 匯出檔（掃描 ${res.scanned} 封）學習 ${res.imported} 條真實回覆`)
    },
    onError: (err) => toast.error(`匯入 .mbox 失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-stone-950/35 backdrop-blur-[2px] animate-fade-in"
      onClick={onClose}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="AI 知識庫、產品目錄與客服語氣"
        className="w-full max-w-2xl bg-white h-full flex flex-col border-l border-[#E7E1D8] shadow-2xl animate-slide-in-right"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-6 py-4 border-b border-[#E7E1D8] flex items-center justify-between gap-3 shrink-0">
          <div>
            <h3 className="text-base font-bold text-stone-900">AI 知識庫、Shopify 產品與客服語氣</h3>
            <p className="text-xs text-stone-500 mt-0.5">
              所有啟用中的資料都會自動作為 AI 生成回覆草稿的參考依據
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="關閉 (Esc)"
            className="rounded-xl p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Tab Strip */}
        <div className="px-6 py-3 border-b border-[#E7E1D8]/80 bg-[#FAF8F5] flex flex-wrap items-center gap-1.5 shrink-0">
          {[
            { id: 'kb' as const, label: `快捷回覆與 FAQ (${meta?.counts.kb_entries ?? 0})` },
            { id: 'products' as const, label: `產品目錄 (${meta?.counts.shopify_products ?? 0})` },
            { id: 'style' as const, label: `客服語氣範本 (${meta?.counts.style_samples ?? 0})` },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setKbTab(t.id)}
              className={`rounded-xl px-3 py-1.5 text-xs font-semibold transition-colors tabular-nums ${
                kbTab === t.id
                  ? 'bg-stone-900 text-white'
                  : 'bg-white border border-[#E7E1D8] text-stone-600 hover:bg-[#F2EADF]'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* Tab Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-4">
          {kbTab === 'kb' && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  value={kbSearch}
                  onChange={(e) => setKbSearch(e.target.value)}
                  placeholder="搜尋快捷回覆或關鍵字…"
                  className="flex-1 rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
                />
                {meta?.cs_quick_reply_sheet_ready && (
                  <button
                    type="button"
                    disabled={syncKbMut.isPending}
                    onClick={() => syncKbMut.mutate()}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50 transition-colors"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${syncKbMut.isPending ? 'animate-spin' : ''}`} />
                    同步 CS Quick Reply 試算表
                  </button>
                )}
              </div>

              <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5] p-4 space-y-2.5">
                <div className="text-xs font-bold text-stone-800">新增店舖知識 / 快捷回覆</div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <input
                    value={kbCat}
                    onChange={(e) => setKbCat(e.target.value)}
                    placeholder="分類（例：分店地址）"
                    className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                  />
                  <input
                    value={kbTitle}
                    onChange={(e) => setKbTitle(e.target.value)}
                    placeholder="標題（例：五間分店地址及營業時間）"
                    className="sm:col-span-2 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                  />
                </div>
                <textarea
                  rows={2}
                  value={kbZh}
                  onChange={(e) => setKbZh(e.target.value)}
                  placeholder="中文內容 / 快捷回覆正文"
                  className="w-full rounded-xl border border-[#E7E1D8] bg-white p-2.5 text-xs focus:border-amber-500 focus:outline-none"
                />
                <div className="flex flex-wrap gap-2">
                  <input
                    value={kbEn}
                    onChange={(e) => setKbEn(e.target.value)}
                    placeholder="英文版本（選填）"
                    className="flex-1 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                  />
                  <button
                    type="button"
                    disabled={!kbTitle.trim() || saveKbMut.isPending}
                    onClick={() => saveKbMut.mutate()}
                    className="rounded-xl bg-amber-700 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-40"
                  >
                    儲存條目
                  </button>
                </div>
              </div>

              {(kbData?.entries || []).length === 0 ? (
                <EmptyState
                  icon={<BookOpen className="h-5 w-5" />}
                  title="暫無知識庫條目"
                  description="可按上方按鈕同步 CS Quick Reply 試算表，或手動新增常見回覆。"
                />
              ) : (
                <div className="space-y-2">
                  {(kbData?.entries || []).map((e) => (
                    <div key={e.id} className="rounded-2xl border border-[#E7E1D8] p-3.5 text-xs space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                          <span className="rounded-md bg-[#F2EADF] px-2 py-0.5 text-[10px] font-bold text-stone-800">
                            {e.category}
                          </span>
                          <span className="font-bold text-stone-900 truncate">{e.title}</span>
                          {e.source === 'google_sheet' && (
                            <span className="rounded-full bg-emerald-50 border border-emerald-200 px-1.5 py-0.2 text-[10px] text-emerald-700 font-semibold">
                              Sheet 同步
                            </span>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => delKbMut.mutate(e.id)}
                          aria-label="刪除條目"
                          className="rounded-lg p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600 shrink-0"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <div className="text-stone-600 whitespace-pre-wrap leading-relaxed">
                        {e.content_zh || e.content_en}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {kbTab === 'products' && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  value={prodSearch}
                  onChange={(e) => setProdSearch(e.target.value)}
                  placeholder="搜尋麵包、蛋糕、成分或價格…"
                  className="flex-1 min-w-[160px] rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs focus:bg-white focus:border-amber-500 focus:outline-none"
                />
                <label className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-2 text-xs font-semibold text-stone-800 hover:bg-[#FAF8F5] cursor-pointer shrink-0">
                  <Upload className="h-3.5 w-3.5 text-amber-700" />
                  <span>{importCatalogMut.isPending ? 'AI 解析目錄中…' : '匯入目錄 (PDF/CSV)'}</span>
                  <input
                    type="file"
                    accept=".pdf,.csv,.xlsx"
                    className="hidden"
                    disabled={importCatalogMut.isPending}
                    onChange={(e) => {
                      const f = e.target.files?.[0]
                      if (f) importCatalogMut.mutate(f)
                      e.target.value = ''
                    }}
                  />
                </label>
                <button
                  type="button"
                  disabled={syncProdMut.isPending}
                  onClick={() => syncProdMut.mutate()}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50 shrink-0"
                >
                  <ShoppingBag className="h-3.5 w-3.5" />
                  {syncProdMut.isPending ? '同步中…' : '同步 Shopify'}
                </button>
              </div>

              {(prodData?.products || []).length === 0 ? (
                <EmptyState
                  icon={<ShoppingBag className="h-5 w-5" />}
                  title="尚未建立產品目錄"
                  description="可按「匯入目錄 (PDF/CSV)」上載門市麵包目錄，或按「同步 Shopify」載入網店產品。"
                />
              ) : (
                <div className="space-y-2">
                  {(prodData?.products || []).map((p) => {
                    const isCatalog = p.shopify_product_id.startsWith('catalog_')
                    return (
                      <div key={p.shopify_product_id} className="rounded-2xl border border-[#E7E1D8] p-3 flex gap-3 text-xs">
                        {p.image_url && (
                          <img
                            src={p.image_url}
                            alt={p.title}
                            className="h-14 w-14 rounded-xl object-cover shrink-0 border border-[#E7E1D8]"
                          />
                        )}
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              {p.product_type && (
                                <span className="rounded-md bg-[#F2EADF] px-1.5 py-0.2 text-[10px] font-bold text-stone-700 shrink-0">
                                  {p.product_type}
                                </span>
                              )}
                              <span className="font-bold text-stone-900 truncate">{p.title}</span>
                              {isCatalog && (
                                <span className="rounded-full bg-amber-50 border border-amber-200 px-1.5 py-0.2 text-[10px] font-semibold text-amber-800 shrink-0">
                                  目錄
                                </span>
                              )}
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span className="font-bold text-amber-800 tabular-nums">
                                {p.price_range}
                              </span>
                              {isCatalog && (
                                <button
                                  type="button"
                                  onClick={() => delProdMut.mutate(p.shopify_product_id)}
                                  aria-label="移除目錄項目"
                                  className="rounded-lg p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
                                >
                                  <Trash2 className="h-3 w-3" />
                                </button>
                              )}
                            </div>
                          </div>
                          <div className="text-[11px] text-stone-500 line-clamp-2 mt-0.5 leading-relaxed">
                            {p.body_text}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </>
          )}

          {kbTab === 'style' && (
            <>
              <div className="rounded-2xl border border-amber-200/90 bg-amber-50/55 p-4 text-xs space-y-2.5">
                <div className="text-amber-950 font-medium leading-relaxed">
                  <strong>WhatsApp 與 Gmail 語氣分開學習：</strong>草擬 WhatsApp 回覆時只會參考 WhatsApp 真實語氣（親切精簡、不加電郵署名）；草擬 Gmail 時只會參考 Gmail 電郵語氣（正式稱呼與結尾）。
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={learnWaStyleMut.isPending}
                    onClick={() => learnWaStyleMut.mutate()}
                    className="rounded-xl bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-50 shrink-0"
                  >
                    {learnWaStyleMut.isPending ? 'AI 精選中…' : '重新精選 WhatsApp 客服語氣'}
                  </button>
                  {meta?.channels.gmail_connected && (
                    <div className="flex flex-wrap items-center gap-1.5 w-full pt-1 border-t border-amber-200/70">
                      <input
                        value={gmailSenderFilter}
                        onChange={(e) => setGmailSenderFilter(e.target.value)}
                        placeholder="指定學習的 CS 同事姓名或電郵（例：cs@ 或同事全名）"
                        className="flex-1 min-w-[200px] rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs text-stone-800 placeholder:text-stone-400 focus:border-amber-500 focus:outline-none"
                      />
                      <button
                        type="button"
                        disabled={learnStyleMut.isPending}
                        onClick={() => learnStyleMut.mutate()}
                        className="rounded-xl bg-amber-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50 shrink-0"
                      >
                        {learnStyleMut.isPending ? '學習中…' : '從 Gmail 學習該同事回覆'}
                      </button>
                    </div>
                  )}
                  <label className="inline-flex items-center gap-1.5 rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs font-semibold text-stone-800 hover:bg-[#FAF8F5] cursor-pointer">
                    <Upload className="h-3.5 w-3.5 text-amber-700" />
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
                </div>
              </div>

              <div className="rounded-2xl border border-[#E7E1D8] bg-[#FAF8F5] p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-xs font-bold text-stone-800">手動新增優秀過往回覆作語氣參考</div>
                  <div className="inline-flex rounded-xl border border-[#E7E1D8] bg-white p-0.5 text-[11px] font-semibold">
                    <button
                      type="button"
                      onClick={() => setStyleChannel('whatsapp')}
                      className={`rounded-lg px-2.5 py-1 transition-colors ${
                        styleChannel === 'whatsapp' ? 'bg-emerald-700 text-white' : 'text-stone-600'
                      }`}
                    >
                      WhatsApp 語氣
                    </button>
                    <button
                      type="button"
                      onClick={() => setStyleChannel('gmail')}
                      className={`rounded-lg px-2.5 py-1 transition-colors ${
                        styleChannel === 'gmail' ? 'bg-amber-700 text-white' : 'text-stone-600'
                      }`}
                    >
                      Gmail 電郵語氣
                    </button>
                  </div>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <input
                    value={styleSnippet}
                    onChange={(e) => setStyleSnippet(e.target.value)}
                    placeholder="客人問咩（選填，例：問生日牌收費／轉取貨時間）"
                    className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                  />
                  <input
                    value={styleStaff}
                    onChange={(e) => setStyleStaff(e.target.value)}
                    placeholder="同事名稱（選填，例：CS 同事）"
                    className="rounded-xl border border-[#E7E1D8] bg-white px-3 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                  />
                </div>
                <textarea
                  rows={3}
                  value={styleReply}
                  onChange={(e) => setStyleReply(e.target.value)}
                  placeholder="貼上一則平時最滿意的真實客人回覆（AI 會按渠道優先模仿這個語氣與格式）"
                  className="w-full rounded-xl border border-[#E7E1D8] bg-white p-2.5 text-xs focus:border-amber-500 focus:outline-none"
                />
                <div className="flex justify-end">
                  <button
                    type="button"
                    disabled={!styleReply.trim() || addStyleMut.isPending}
                    onClick={() => addStyleMut.mutate()}
                    className="rounded-xl bg-amber-700 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-40"
                  >
                    加入 {styleChannel === 'whatsapp' ? 'WhatsApp' : 'Gmail'} 語氣庫
                  </button>
                </div>
              </div>

              {/* Channel Filter Pills for Saved Style Samples */}
              <div className="flex items-center gap-1.5">
                {[
                  { id: 'all' as const, label: `全部 (${styleData?.counts?.all ?? styleData?.samples.length ?? 0})` },
                  { id: 'whatsapp' as const, label: `WhatsApp (${styleData?.counts?.whatsapp ?? 0})` },
                  { id: 'gmail' as const, label: `Gmail (${styleData?.counts?.gmail ?? 0})` },
                ].map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setStyleChannelFilter(f.id)}
                    className={`rounded-xl px-3 py-1 text-[11px] font-semibold transition-colors tabular-nums ${
                      styleChannelFilter === f.id
                        ? 'bg-stone-900 text-white'
                        : 'bg-white border border-[#E7E1D8] text-stone-600 hover:bg-[#FAF8F5]'
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>

              <div className="space-y-2">
                {(styleData?.samples || []).map((s) => {
                  const isWa = (s.channel || '').toLowerCase() === 'whatsapp'
                  return (
                    <div key={s.id} className="rounded-2xl border border-[#E7E1D8] p-3.5 text-xs space-y-1.5">
                      <div className="flex items-center justify-between text-[11px] text-stone-400 gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span
                            className={`rounded-md border px-1.5 py-0.2 text-[10px] font-bold shrink-0 ${
                              isWa
                                ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                                : 'bg-rose-50 text-rose-700 border-rose-200'
                            }`}
                          >
                            {isWa ? 'WhatsApp' : 'Gmail'}
                          </span>
                          <span className="font-bold text-stone-700 truncate">{s.staff_name || 'CS Team'}</span>
                          {s.customer_snippet && (
                            <span className="text-[10px] text-stone-400 truncate">· 問：{s.customer_snippet}</span>
                          )}
                        </div>
                        <button
                          type="button"
                          onClick={() => delStyleMut.mutate(s.id)}
                          aria-label="刪除語氣範本"
                          className="rounded-lg p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600 shrink-0"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <div className="text-stone-700 whitespace-pre-wrap leading-relaxed">{s.staff_reply}</div>
                    </div>
                  )
                })}
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  )
}
