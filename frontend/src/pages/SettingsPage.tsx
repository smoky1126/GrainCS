import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Search, Trash2 } from 'lucide-react'
import { api } from '../api'

export function SettingsPage() {
  const qc = useQueryClient()
  const [filter, setFilter] = useState('')
  const [sku, setSku] = useState('')
  const [nameEn, setNameEn] = useState('')
  const [nameZh, setNameZh] = useState('')

  const { data: skuData } = useQuery({
    queryKey: ['skus'],
    queryFn: api.listSkus,
  })

  const { data: auditData } = useQuery({
    queryKey: ['audit'],
    queryFn: api.listAuditLogs,
  })

  const saveMut = useMutation({
    mutationFn: api.saveSku,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['skus'] })
      qc.invalidateQueries({ queryKey: ['audit'] })
      setSku('')
      setNameEn('')
      setNameZh('')
    },
  })

  const delMut = useMutation({
    mutationFn: api.deleteSku,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['skus'] })
      qc.invalidateQueries({ queryKey: ['audit'] })
    },
  })

  const filteredSkus = (skuData?.skus || []).filter((s) => {
    if (!filter.trim()) return true
    const f = filter.toLowerCase()
    return (
      s.sku.toLowerCase().includes(f) ||
      s.name_en.toLowerCase().includes(f) ||
      s.name_zh.toLowerCase().includes(f)
    )
  })

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-stone-900">系統設定與 SKU 對照表</h1>
        <p className="text-sm text-stone-500 mt-0.5">
          取代 Google Sheet `SKU List` 公式查找 — 修改後立即生效，全部記錄於稽核日誌
        </p>
      </div>

      {/* Add/Update SKU Form */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (!sku.trim()) return
          saveMut.mutate({ sku: sku.trim(), name_en: nameEn.trim(), name_zh: nameZh.trim() })
        }}
        className="rounded-2xl border border-stone-200 bg-white p-4 grid grid-cols-1 sm:grid-cols-4 gap-3 items-end"
      >
        <div>
          <label className="block text-xs font-semibold text-stone-500 mb-1">SKU 編號</label>
          <input
            type="text"
            value={sku}
            onChange={(e) => setSku(e.target.value)}
            placeholder="例如 A001"
            className="w-full rounded-xl border border-stone-200 bg-[#FAF8F5] px-3 py-2 text-sm uppercase focus:border-amber-500 focus:outline-none"
          />
        </div>
        <div>
          <label className="block text-xs font-semibold text-stone-500 mb-1">英文名稱 (Shopify)</label>
          <input
            type="text"
            value={nameEn}
            onChange={(e) => setNameEn(e.target.value)}
            placeholder="Classic Croissant"
            className="w-full rounded-xl border border-stone-200 bg-[#FAF8F5] px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
          />
        </div>
        <div>
          <label className="block text-xs font-semibold text-stone-500 mb-1">中文顯示名稱 (廚房)</label>
          <input
            type="text"
            value={nameZh}
            onChange={(e) => setNameZh(e.target.value)}
            placeholder="經典牛角"
            className="w-full rounded-xl border border-stone-200 bg-[#FAF8F5] px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
          />
        </div>
        <button
          type="submit"
          disabled={saveMut.isPending}
          className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-amber-700 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-800"
        >
          <Plus className="h-4 w-4" /> 新增 / 更新 SKU
        </button>
      </form>

      {/* SKU List Table */}
      <div className="rounded-2xl border border-stone-200 bg-white overflow-hidden">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-stone-100 px-4 py-3">
          <span className="text-sm font-bold text-stone-800">
            SKU 對照表 ({filteredSkus.length} / {skuData?.skus.length ?? 0})
          </span>
          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-stone-400" />
            <input
              type="text"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="搜尋 SKU / 中英文名…"
              className="w-full rounded-xl border border-stone-200 bg-[#FAF8F5] pl-8 pr-3 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
            />
          </div>
        </div>
        <div className="max-h-96 overflow-y-auto">
          <table className="w-full text-left text-sm">
            <thead className="sticky top-0 bg-stone-50 text-xs font-bold text-stone-500 border-b border-stone-100">
              <tr>
                <th className="px-4 py-2.5 w-28">SKU</th>
                <th className="px-3 py-2.5">中文名稱</th>
                <th className="px-3 py-2.5">英文名稱</th>
                <th className="px-3 py-2.5 w-16 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-100">
              {filteredSkus.slice(0, 150).map((item) => (
                <tr key={item.sku} className="hover:bg-stone-50/70">
                  <td className="px-4 py-2 font-mono text-xs font-bold text-stone-700">{item.sku}</td>
                  <td className="px-3 py-2 font-medium text-stone-900">{item.name_zh}</td>
                  <td className="px-3 py-2 text-stone-500">{item.name_en}</td>
                  <td className="px-3 py-2 text-right">
                    <button
                      type="button"
                      onClick={() => delMut.mutate(item.sku)}
                      className="rounded-lg p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
                      title="刪除"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Recent Audit Log */}
      <div className="rounded-2xl border border-stone-200 bg-white overflow-hidden">
        <div className="border-b border-stone-100 px-4 py-3 text-sm font-bold text-stone-800">
          最近操作稽核日誌 (Audit Log)
        </div>
        <div className="divide-y divide-stone-100 text-xs">
          {(auditData?.logs || []).slice(0, 15).map((log) => (
            <div key={log.id} className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2">
              <div>
                <span className="font-semibold text-stone-800">{log.actor_email}</span>
                <span className="mx-1.5 rounded bg-stone-100 px-1.5 py-0.5 font-mono text-stone-600">
                  {log.action}
                </span>
                <span className="text-stone-500">
                  {log.target_type} #{log.target_id}
                </span>
              </div>
              <span className="text-stone-400 tabular-nums">{log.created_at}</span>
            </div>
          ))}
          {!auditData?.logs.length && (
            <div className="px-4 py-6 text-center text-stone-400">暫無操作紀錄</div>
          )}
        </div>
      </div>
    </div>
  )
}
