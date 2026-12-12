import type {
  AuditLogRecord,
  DashboardSummary,
  ForecastMetaResponse,
  ForecastRule,
  ForecastRunResponse,
  M18MatrixResponse,
  MeResponse,
  OrderDetailResponse,
  OrderRecord,
  OrderSlice,
  OrdersListResponse,
  ProductionAuditBatch,
  ProductionCellEditDiff,
  ProductionParseResponse,
  ProductionSheetResponse,
  SkuRecord,
  UserRole,
} from './types'

let devRoleOverride: UserRole | '' = ''

export function setDevRoleOverride(role: UserRole | '') {
  devRoleOverride = role
}

export function getDevRoleOverride(): UserRole | '' {
  return devRoleOverride
}

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (devRoleOverride) {
    headers.set('X-Dev-Role', devRoleOverride)
  }
  if (init?.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await fetch(url, { ...init, headers })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(text || `HTTP ${res.status}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  getMe: () => apiFetch<MeResponse>('/api/me'),

  getDashboard: (refDate?: string) => {
    const qs = refDate ? `?ref_date=${encodeURIComponent(refDate)}` : ''
    return apiFetch<DashboardSummary>(`/api/dashboard/summary${qs}`)
  },

  listOrders: (params: {
    slice: OrderSlice
    shop?: string
    q?: string
    largeOnly?: boolean
    mooncakeOnly?: boolean
    needsCheckOnly?: boolean
    refDate?: string
    limit?: number
  }) => {
    const sp = new URLSearchParams()
    sp.set('slice', params.slice)
    if (params.shop) sp.set('shop', params.shop)
    if (params.q) sp.set('q', params.q)
    if (params.largeOnly) sp.set('large_only', 'true')
    if (params.mooncakeOnly) sp.set('mooncake_only', 'true')
    if (params.needsCheckOnly) sp.set('needs_check_only', 'true')
    if (params.refDate) sp.set('ref_date', params.refDate)
    if (params.limit) sp.set('limit', String(params.limit))
    return apiFetch<OrdersListResponse>(`/api/orders?${sp.toString()}`)
  },

  getOrderDetail: (orderId: string) =>
    apiFetch<OrderDetailResponse>(`/api/orders/${encodeURIComponent(orderId)}`),

  patchOrder: (
    orderId: string,
    payload: {
      kitchen_checked?: boolean
      internal_note?: string
      dispatch_shop?: string
      pickup_date?: string
      time_slot?: string
      shop_code?: string
      shop_label?: string
      fulfillment_method?: string
      birthday_plate?: string
      customer_note?: string
      payment_status?: string
      fulfillment_status?: string
      clear_overrides?: boolean
      sync_to_sheet?: boolean
    },
  ) =>
    apiFetch<{
      order: OrderRecord
      sheet_sync?: { synced: boolean; status: string; detail?: string; row?: number } | null
    }>(`/api/orders/${encodeURIComponent(orderId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  resolveConflict: (orderId: string, decision: 'accept_shopify' | 'keep_cs') =>
    apiFetch<{
      order: OrderRecord
      sheet_sync?: { synced: boolean; status: string; detail?: string; row?: number } | null
    }>(`/api/orders/${encodeURIComponent(orderId)}/resolve-conflict`, {
      method: 'POST',
      body: JSON.stringify({ decision, sync_to_sheet: true }),
    }),

  listSkus: () => apiFetch<{ skus: SkuRecord[] }>('/api/settings/skus'),

  saveSku: (payload: { sku: string; name_en: string; name_zh: string; category?: string }) =>
    apiFetch<{ sku: SkuRecord }>('/api/settings/skus', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  deleteSku: (sku: string) =>
    apiFetch<{ deleted: string }>(`/api/settings/skus/${encodeURIComponent(sku)}`, {
      method: 'DELETE',
    }),

  listAuditLogs: () => apiFetch<{ logs: AuditLogRecord[] }>('/api/settings/audit'),

  // ---------- Phase 2: Module 3 (M18 Daily Exporter) ----------
  getM18Matrix: (targetDate: string, refresh = false) => {
    const sp = new URLSearchParams()
    if (targetDate) sp.set('target_date', targetDate)
    if (refresh) sp.set('refresh', 'true')
    return apiFetch<M18MatrixResponse>(`/api/m18/matrix?${sp.toString()}`)
  },

  updateM18Status: (payload: {
    target_date: string
    shop_code: string
    category: string
    status: 'pending' | 'downloaded' | 'uploaded'
  }) =>
    apiFetch<{ status: string }>('/api/m18/status', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  // ---------- Phase 2: Module 4 (Forecast Studio) ----------
  getForecastMeta: () => apiFetch<ForecastMetaResponse>('/api/forecast/meta'),

  runForecast: (payload: {
    shops: string[]
    category: string
    months: { year: number; month: number }[]
    exclude_dates: string[]
    buffer_pct: number
    sell_out_buffer: number
    sync_from_drive?: boolean
    force_refresh?: boolean
    compare_production_sheet?: boolean
  }) =>
    apiFetch<ForecastRunResponse>('/api/forecast/run', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  saveForecastRule: (payload: {
    rule_type: string
    source_match: string
    target_skus: string[]
    multiplier: number
    enabled: boolean
    note: string
  }) =>
    apiFetch<{ rule: ForecastRule; rules: ForecastRule[] }>('/api/forecast/rules', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  deleteForecastRule: (ruleId: number) =>
    apiFetch<{ deleted: number; rules: ForecastRule[] }>(`/api/forecast/rules/${ruleId}`, {
      method: 'DELETE',
    }),

  exportForecastToDrive: (payload: {
    shop_code: string
    category: string
    months: { year: number; month: number }[]
    exclude_dates: string[]
    buffer_pct: number
    sell_out_buffer: number
    save_to_drive: boolean
  }) =>
    apiFetch<{ uploaded: boolean; file: { id: string; name: string; webViewLink?: string } }>(
      '/api/forecast/export-xlsx',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  importForecastXlsx: async (formData: FormData) => {
    const headers = new Headers()
    if (devRoleOverride) headers.set('X-Dev-Role', devRoleOverride)
    const res = await fetch('/api/forecast/import-xlsx', {
      method: 'POST',
      headers,
      body: formData,
    })
    if (!res.ok) {
      throw new Error((await res.text()) || `HTTP ${res.status}`)
    }
    return res.json()
  },

  // ---------- Phase 2: Module 5 (Production Qty Editor) ----------
  getProductionSheet: (refresh = false) =>
    apiFetch<ProductionSheetResponse>(`/api/production-qty/sheet${refresh ? '?refresh=true' : ''}`),

  previewProductionEdits: (
    edits: { sheet_tab: string; cell_a1: string; new_value: number | string | null; reason?: string }[],
  ) =>
    apiFetch<{
      edits: ProductionCellEditDiff[]
      errors: string[]
      dough_impacts: ProductionParseResponse['dough_impacts']
    }>('/api/production-qty/preview', {
      method: 'POST',
      body: JSON.stringify({ edits }),
    }),

  parseMomInstruction: (instruction: string, defaultShop?: string) =>
    apiFetch<ProductionParseResponse>('/api/production-qty/parse-instruction', {
      method: 'POST',
      body: JSON.stringify({ instruction, default_shop: defaultShop }),
    }),

  applyProductionEdits: (
    edits: { sheet_tab: string; cell_a1: string; new_value: number | string | null; reason?: string }[],
    instructionNote = '',
  ) =>
    apiFetch<{
      batch_id: string
      updated_cells: number
      edits: ProductionCellEditDiff[]
    }>('/api/production-qty/apply', {
      method: 'POST',
      body: JSON.stringify({ edits, instruction_note: instructionNote }),
    }),

  undoProductionBatch: (batchId: string) =>
    apiFetch<{ batch_id: string; restored_cells: number }>(
      `/api/production-qty/undo/${encodeURIComponent(batchId)}`,
      { method: 'POST' },
    ),

  listProductionAudit: () =>
    apiFetch<{ batches: ProductionAuditBatch[] }>('/api/production-qty/audit'),
}

export function shopBadgeClasses(color: string): string {
  switch (color) {
    case 'rose':
      return 'bg-rose-50 text-rose-700 border-rose-200'
    case 'blue':
      return 'bg-sky-50 text-sky-700 border-sky-200'
    case 'amber':
      return 'bg-amber-50 text-amber-800 border-amber-200'
    case 'emerald':
      return 'bg-emerald-50 text-emerald-700 border-emerald-200'
    case 'violet':
      return 'bg-violet-50 text-violet-700 border-violet-200'
    case 'teal':
      return 'bg-teal-50 text-teal-700 border-teal-200'
    default:
      return 'bg-stone-100 text-stone-700 border-stone-200'
  }
}

export function shopDotColor(color: string): string {
  switch (color) {
    case 'rose':
      return 'bg-rose-500'
    case 'blue':
      return 'bg-sky-500'
    case 'amber':
      return 'bg-amber-500'
    case 'emerald':
      return 'bg-emerald-500'
    case 'violet':
      return 'bg-violet-500'
    case 'teal':
      return 'bg-teal-500'
    default:
      return 'bg-stone-400'
  }
}
