import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  BookMarked,
  CheckCircle2,
  ClipboardList,
  PencilLine,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api'
import { ConfirmDialog, EmptyState, PageHeader, useToast } from '../components/ui'
import type { MeResponse, SkuRecord } from '../types'

interface SettingsPageProps {
  me: MeResponse
}

type SettingsTab = 'skus' | 'sync' | 'audit'

const ACTION_LABELS_ZH: Record<string, string> = {
  order_cs_correction: '訂單人工修正',
  order_update: '訂單狀態更新',
  payment_proof_confirmed: '確認入數付款',
  conflict_accept_shopify: '衝突處理（套用 Shopify）',
  conflict_keep_cs: '衝突處理（保留 CS）',
  sku_upsert: 'SKU 新增 / 更新',
  sku_delete: 'SKU 刪除',
  m18_status_update: 'M18 上傳狀態更新',
  forecast_rule_upsert: '預測規則更新',
  forecast_rule_delete: '預測規則刪除',
  production_qty_apply: '落貨表寫入更新',
  production_qty_undo: '落貨表一鍵還原',
  inbox_reply_sent: '收件箱回覆',
  kb_entry_save: '知識庫條目儲存',
  kb_entry_delete: '知識庫條目刪除',
}

function formatHkTimestamp(iso: string): string {
  if (!iso) return '—'
  try {
    const dt = new Date(iso)
    if (Number.isNaN(dt.getTime())) return iso.replace('T', ' ').slice(0, 16)
    return new Intl.DateTimeFormat('zh-HK', {
      timeZone: 'Asia/Hong_Kong',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(dt)
  } catch {
    return iso.replace('T', ' ').slice(0, 16)
  }
}

export function SettingsPage({ me }: SettingsPageProps) {
  const qc = useQueryClient()
  const toast = useToast()
  const [tab, setTab] = useState<SettingsTab>('skus')

  // SKU Form state
  const [filter, setFilter] = useState('')
  const [editingSku, setEditingSku] = useState<string | null>(null)
  const [sku, setSku] = useState('')
  const [nameEn, setNameEn] = useState('')
  const [nameZh, setNameZh] = useState('')
  const [pendingDeleteSku, setPendingDeleteSku] = useState<SkuRecord | null>(null)

  const { data: skuData } = useQuery({
    queryKey: ['skus'],
    queryFn: api.listSkus,
  })

  const { data: syncData, isFetching: syncFetching, refetch: refetchSync } = useQuery({
    queryKey: ['sync-logs'],
    queryFn: api.listSyncLogs,
    enabled: tab === 'sync',
  })

  const { data: auditData, isFetching: auditFetching, refetch: refetchAudit } = useQuery({
    queryKey: ['audit'],
    queryFn: api.listAuditLogs,
    enabled: tab === 'audit',
  })

  const saveMut = useMutation({
    mutationFn: api.saveSku,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['skus'] })
      qc.invalidateQueries({ queryKey: ['audit'] })
      toast.success(editingSku ? `已更新 SKU ${res.sku.sku}` : `已新增 SKU ${res.sku.sku}`)
      setEditingSku(null)
      setSku('')
      setNameEn('')
      setNameZh('')
    },
    onError: (err) => toast.error(`儲存失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const delMut = useMutation({
    mutationFn: api.deleteSku,
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['skus'] })
      qc.invalidateQueries({ queryKey: ['audit'] })
      if (editingSku === res.deleted) {
        setEditingSku(null)
        setSku('')
        setNameEn('')
        setNameZh('')
      }
      setPendingDeleteSku(null)
      toast.info(`已刪除 SKU ${res.deleted}`)
    },
    onError: (err) => toast.error(`刪除失敗：${err instanceof Error ? err.message : String(err)}`),
  })

  const handleEditSku = (item: SkuRecord) => {
    setEditingSku(item.sku)
    setSku(item.sku)
    setNameEn(item.name_en)
    setNameZh(item.name_zh)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  const handleCancelEdit = () => {
    setEditingSku(null)
    setSku('')
    setNameEn('')
    setNameZh('')
  }

  const filteredSkus = (skuData?.skus || []).filter((s) => {
    if (!filter.trim()) return true
    const f = filter.toLowerCase()
    return (
      s.sku.toLowerCase().includes(f) ||
      s.name_en.toLowerCase().includes(f) ||
      s.name_zh.toLowerCase().includes(f)
    )
  })

  const integrations = [
    { label: 'Shopify 即時入單 Webhook', on: me.integrations.shopify_webhook },
    { label: 'Shopify Admin API 校對', on: me.integrations.shopify_admin },
    { label: 'AppSheet 試算表同步', on: me.integrations.appsheet_sheet_mirror },
    { label: '出貨 Google Sheet 資料夾', on: Boolean(me.integrations.shipping_drive) },
    { label: '分店熟包落貨表連線', on: Boolean(me.integrations.production_qty_sheet) },
    { label: 'AI 助手 (Vertex AI)', on: Boolean(me.integrations.gemini_ai) },
    { label: 'Gmail 客服收件箱', on: Boolean(me.integrations.gmail_inbox) },
    { label: 'WhatsApp 統一收件箱', on: Boolean(me.integrations.whatsapp_inbox) },
  ]

  return (
    <div className="space-y-5">
      <PageHeader
        title="SKU 字典與系統設定"
        subtitle="管理廚房中文顯示名稱、檢視外部服務連線狀態與系統同步及操作紀錄"
      />

      {/* 3-Tab Switcher */}
      <div className="inline-flex flex-wrap rounded-2xl border border-[#E7E1D8] bg-white p-1 shadow-2xs">
        {[
          { id: 'skus' as const, label: `SKU 對照表 (${skuData?.skus.length ?? 0})`, icon: BookMarked },
          { id: 'sync' as const, label: '連線與同步紀錄', icon: Activity },
          { id: 'audit' as const, label: '操作稽核日誌', icon: ClipboardList },
        ].map((t) => {
          const Icon = t.icon
          const active = tab === t.id
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-xs font-semibold transition-colors tabular-nums ${
                active
                  ? 'bg-[#F2EADF] text-stone-900'
                  : 'text-stone-500 hover:text-stone-900'
              }`}
            >
              <Icon className={`h-3.5 w-3.5 ${active ? 'text-amber-800' : 'text-stone-400'}`} />
              {t.label}
            </button>
          )
        })}
      </div>

      {/* TAB 1: SKU DICTIONARY */}
      {tab === 'skus' && (
        <div className="space-y-4">
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (!sku.trim()) return
              saveMut.mutate({ sku: sku.trim(), name_en: nameEn.trim(), name_zh: nameZh.trim() })
            }}
            className="rounded-2xl border border-[#E7E1D8] bg-white p-4 sm:p-5 space-y-3 shadow-[0_1px_2px_rgba(28,25,23,0.03)]"
          >
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs font-bold text-stone-800 flex items-center gap-1.5">
                {editingSku ? (
                  <>
                    <PencilLine className="h-3.5 w-3.5 text-amber-700" />
                    正在編輯 SKU：<span className="font-mono text-amber-800">{editingSku}</span>
                  </>
                ) : (
                  <>
                    <Plus className="h-3.5 w-3.5 text-amber-700" />
                    新增或更新 SKU 對照
                  </>
                )}
              </div>
              {editingSku && (
                <button
                  type="button"
                  onClick={handleCancelEdit}
                  className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-stone-500 hover:bg-[#FAF8F5] hover:text-stone-900"
                >
                  <X className="h-3.5 w-3.5" /> 取消編輯
                </button>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
              <div>
                <label className="block text-[11px] font-semibold text-stone-500 mb-1">SKU 編號</label>
                <input
                  type="text"
                  value={sku}
                  onChange={(e) => setSku(e.target.value)}
                  placeholder="例：A001"
                  className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm font-mono uppercase focus:bg-white focus:border-amber-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-stone-500 mb-1">英文名稱 (Shopify)</label>
                <input
                  type="text"
                  value={nameEn}
                  onChange={(e) => setNameEn(e.target.value)}
                  placeholder="Classic Croissant"
                  className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm focus:bg-white focus:border-amber-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-stone-500 mb-1">中文顯示名稱（廚房）</label>
                <input
                  type="text"
                  value={nameZh}
                  onChange={(e) => setNameZh(e.target.value)}
                  placeholder="經典牛角"
                  className="w-full rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-sm focus:bg-white focus:border-amber-500 focus:outline-none"
                />
              </div>
              <button
                type="submit"
                disabled={!sku.trim() || saveMut.isPending}
                className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-xs sm:text-sm font-semibold text-white hover:bg-amber-800 disabled:opacity-40 shadow-xs transition-colors"
              >
                {editingSku ? <PencilLine className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
                {editingSku ? '儲存更新' : '新增 / 更新'}
              </button>
            </div>
          </form>

          <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#E7E1D8] bg-[#FAF8F5]/75 px-4 py-3">
              <div className="text-xs font-bold text-stone-800 tabular-nums">
                SKU 列表（顯示 {filteredSkus.length} / {skuData?.skus.length ?? 0} · 點擊任何一列可快速編輯）
              </div>
              <div className="relative w-full sm:w-64">
                <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-stone-400" />
                <input
                  type="text"
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                  placeholder="搜尋 SKU / 中英文名…"
                  className="w-full rounded-xl border border-[#E7E1D8] bg-white pl-8 pr-3 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                />
              </div>
            </div>

            {filteredSkus.length === 0 ? (
              <div className="p-6">
                <EmptyState
                  icon={<BookMarked className="h-5 w-5" />}
                  title="找不到符合的 SKU"
                  description="可嘗試其他關鍵字，或直接在上方表單新增對照。"
                  className="border-0 bg-transparent"
                />
              </div>
            ) : (
              <div className="max-h-[55vh] overflow-y-auto">
                <table className="w-full text-left text-sm">
                  <thead className="sticky top-0 bg-[#FAF8F5] text-xs font-bold text-stone-500 border-b border-[#E7E1D8]">
                    <tr>
                      <th className="px-4 py-2.5 w-28">SKU</th>
                      <th className="px-3 py-2.5">中文名稱</th>
                      <th className="px-3 py-2.5">英文名稱</th>
                      <th className="px-4 py-2.5 w-24 text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E1D8]/60">
                    {filteredSkus.slice(0, 200).map((item) => {
                      const isEditing = editingSku === item.sku
                      return (
                        <tr
                          key={item.sku}
                          onClick={() => handleEditSku(item)}
                          className={`cursor-pointer transition-colors ${
                            isEditing ? 'bg-amber-50/70' : 'hover:bg-[#FAF8F5]'
                          }`}
                        >
                          <td className="px-4 py-2.5 font-mono text-xs font-bold text-stone-700">
                            {item.sku}
                          </td>
                          <td className="px-3 py-2.5 text-[13px] font-medium text-stone-900">
                            {item.name_zh || '—'}
                          </td>
                          <td className="px-3 py-2.5 text-xs text-stone-500">{item.name_en || '—'}</td>
                          <td
                            className="px-4 py-2.5 text-right whitespace-nowrap"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              onClick={() => handleEditSku(item)}
                              className="rounded-lg p-1.5 text-stone-400 hover:bg-amber-50 hover:text-amber-800 transition-colors"
                              title="編輯"
                            >
                              <PencilLine className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => setPendingDeleteSku(item)}
                              className="ml-0.5 rounded-lg p-1.5 text-stone-400 hover:bg-rose-50 hover:text-rose-600 transition-colors"
                              title="刪除"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: INTEGRATIONS & SYNC LOGS */}
      {tab === 'sync' && (
        <div className="space-y-4">
          <div className="rounded-2xl border border-[#E7E1D8] bg-white p-5 shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <h2 className="text-sm font-bold text-stone-900 mb-3">外部整合連線狀態</h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 text-xs">
              {integrations.map((item) => (
                <div
                  key={item.label}
                  className="flex items-center justify-between gap-2 rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]/70 px-3 py-2.5"
                >
                  <span className="font-medium text-stone-700 truncate">{item.label}</span>
                  <span
                    className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                      item.on ? 'bg-emerald-50 text-emerald-700' : 'bg-stone-100 text-stone-500'
                    }`}
                  >
                    <CheckCircle2 className="h-3 w-3" />
                    {item.on ? '已連線' : '待設定'}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
            <div className="flex items-center justify-between border-b border-[#E7E1D8] bg-[#FAF8F5]/75 px-4 py-3">
              <span className="text-xs font-bold text-stone-800">最近自動與手動同步紀錄</span>
              <button
                type="button"
                onClick={() => refetchSync()}
                className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1 text-xs font-semibold text-stone-600 hover:bg-[#FAF8F5]"
              >
                <RefreshCw className={`h-3 w-3 ${syncFetching ? 'animate-spin text-amber-700' : ''}`} />
                重新整理
              </button>
            </div>

            {!syncData?.logs.length ? (
              <div className="p-6">
                <EmptyState icon={<Activity className="h-5 w-5" />} title="暫無同步紀錄" className="border-0 bg-transparent" />
              </div>
            ) : (
              <div className="divide-y divide-[#E7E1D8]/60 text-xs">
                {syncData.logs.map((log) => (
                  <div key={log.id} className="px-4 py-3 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                          log.status === 'ok'
                            ? 'bg-emerald-50 text-emerald-700'
                            : log.status === 'skipped'
                              ? 'bg-stone-100 text-stone-500'
                              : 'bg-rose-50 text-rose-700'
                        }`}
                      >
                        {log.status === 'ok' ? '成功' : log.status === 'skipped' ? '略過' : log.status}
                      </span>
                      <span className="font-mono font-semibold text-stone-800">{log.job_name}</span>
                      <span className="text-stone-500 tabular-nums">({log.records_processed} 筆)</span>
                      {log.detail && <span className="text-stone-500 truncate max-w-md">{log.detail}</span>}
                    </div>
                    <span className="text-stone-400 tabular-nums shrink-0">
                      {formatHkTimestamp(log.created_at)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: AUDIT LOGS */}
      {tab === 'audit' && (
        <div className="rounded-2xl border border-[#E7E1D8] bg-white overflow-hidden shadow-[0_1px_2px_rgba(28,25,23,0.03)]">
          <div className="flex items-center justify-between border-b border-[#E7E1D8] bg-[#FAF8F5]/75 px-4 py-3">
            <span className="text-xs font-bold text-stone-800">最近操作稽核日誌</span>
            <button
              type="button"
              onClick={() => refetchAudit()}
              className="inline-flex items-center gap-1 rounded-xl border border-[#E7E1D8] bg-white px-2.5 py-1 text-xs font-semibold text-stone-600 hover:bg-[#FAF8F5]"
            >
              <RefreshCw className={`h-3 w-3 ${auditFetching ? 'animate-spin text-amber-700' : ''}`} />
              重新整理
            </button>
          </div>

          {!auditData?.logs.length ? (
            <div className="p-6">
              <EmptyState icon={<ClipboardList className="h-5 w-5" />} title="暫無操作紀錄" className="border-0 bg-transparent" />
            </div>
          ) : (
            <div className="divide-y divide-[#E7E1D8]/60 text-xs">
              {auditData.logs.slice(0, 40).map((log) => (
                <div key={log.id} className="px-4 py-3 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span className="font-semibold text-stone-800">{log.actor_email}</span>
                    <span className="rounded-lg bg-[#F2EADF] px-2 py-0.5 font-semibold text-stone-800">
                      {ACTION_LABELS_ZH[log.action] || log.action}
                    </span>
                    <span className="text-stone-500 font-mono">
                      {log.target_type} #{log.target_id}
                    </span>
                  </div>
                  <span className="text-stone-400 tabular-nums shrink-0">
                    {formatHkTimestamp(log.created_at)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Safe SKU Delete Confirmation Dialog */}
      <ConfirmDialog
        open={Boolean(pendingDeleteSku)}
        title={`確定刪除 SKU「${pendingDeleteSku?.sku || ''}」？`}
        description={
          pendingDeleteSku
            ? `即將移除「${pendingDeleteSku.name_zh || pendingDeleteSku.name_en || pendingDeleteSku.sku}」的對照設定，未來新入單將改回顯示 Shopify 原英文品名。`
            : undefined
        }
        confirmLabel="確認刪除"
        tone="danger"
        isPending={delMut.isPending}
        onConfirm={() => {
          if (pendingDeleteSku) delMut.mutate(pendingDeleteSku.sku)
        }}
        onCancel={() => setPendingDeleteSku(null)}
      />
    </div>
  )
}
