import type {
  AiDraftResponse,
  AuditLogRecord,
  DashboardSummary,
  ForecastMetaResponse,
  ForecastRule,
  ForecastRunResponse,
  GrainErpSyncResponse,
  InboxMetaResponse,
  InboxThreadDetailResponse,
  InboxThreadsResponse,
  KbEntry,
  M18MatrixResponse,
  MeResponse,
  OrderDetailResponse,
  OrderHistoryResponse,
  OrderRecord,
  OrderSlice,
  OrdersListResponse,
  ProductionAuditBatch,
  ProductionCellEditDiff,
  ProductionParseResponse,
  ProductionSheetResponse,
  ShopifyProductRecord,
  SkuRecord,
  SpecialProductionPlan,
  StyleSampleRecord,
  SyncLogRecord,
  UserRole,
  WatchdogLatestResponse,
} from './types'

let devRoleOverride: UserRole | '' = ''
let sessionReloadScheduled = false

export function setDevRoleOverride(role: UserRole | '') {
  devRoleOverride = role
}

export function getDevRoleOverride(): UserRole | '' {
  return devRoleOverride
}

function triggerSessionExpiredReload(): never {
  if (!sessionReloadScheduled) {
    sessionReloadScheduled = true
    window.setTimeout(() => {
      window.location.reload()
    }, 900)
  }
  throw new Error('登入工作階段已逾時，正在自動重新整理並返回登入頁面…')
}

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (devRoleOverride) {
    headers.set('X-Dev-Role', devRoleOverride)
  }
  const isFormData = typeof FormData !== 'undefined' && init?.body instanceof FormData
  if (init?.body && !isFormData && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let res: Response
  try {
    // Use redirect:'manual' so expired Cloudflare Access 302 redirects are detected cleanly
    // instead of failing CORS with an opaque "Failed to fetch" TypeError.
    res = await fetch(url, { ...init, headers, redirect: 'manual' })
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err)
    if (/failed to fetch|networkerror|load failed/i.test(msg)) {
      throw new Error('無法連接伺服器（若長時間未操作，請按 F5 重新整理並重新登入）')
    }
    throw err
  }

  if (res.type === 'opaqueredirect' || res.status === 0) {
    triggerSessionExpiredReload()
  }

  const contentType = (res.headers.get('content-type') || '').toLowerCase()
  if (res.ok && contentType.includes('text/html')) {
    triggerSessionExpiredReload()
  }

  if (!res.ok) {
    const text = await res.text()
    if (res.status === 401 && /cloudflare|access/i.test(text)) {
      triggerSessionExpiredReload()
    }
    if (contentType.includes('application/json')) {
      try {
        const parsed = JSON.parse(text) as { detail?: unknown }
        if (typeof parsed?.detail === 'string' && parsed.detail.trim()) {
          throw new Error(parsed.detail.trim())
        }
      } catch (e) {
        if (e instanceof Error && e.message && !e.message.startsWith('Unexpected')) {
          throw e
        }
      }
    }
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
    channel?: string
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
    if (params.channel) sp.set('channel', params.channel)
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

  getOrderHistory: (orderId: string) =>
    apiFetch<OrderHistoryResponse>(`/api/orders/${encodeURIComponent(orderId)}/history`),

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
      sync_to_shopify?: boolean
    },
  ) =>
    apiFetch<{
      order: OrderRecord
      sheet_sync?: { synced: boolean; status: string; detail?: string; row?: number } | null
      shopify_sync?: { synced: boolean; status: string; detail?: string } | null
    }>(`/api/orders/${encodeURIComponent(orderId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  contactOrderByEmail: (
    orderId: string,
    payload: { subject: string; body_text: string; from_alias?: string },
  ) =>
    apiFetch<{ sent: boolean; to: string; external_message_id?: string; inbox_thread_id?: number | null }>(
      `/api/orders/${encodeURIComponent(orderId)}/contact-email`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  contactOrderByWhatsapp: (
    orderId: string,
    payload: { body_text: string; mode?: 'auto' | 'log_only' },
  ) =>
    apiFetch<{
      sent: boolean
      sent_via: 'ycloud_api' | 'wa_me_fallback' | 'wa_me_logged'
      inbox_thread_id?: number | null
      detail?: string
    }>(`/api/orders/${encodeURIComponent(orderId)}/contact-whatsapp`, {
      method: 'POST',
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

  syncWorkingFileSheet: () =>
    apiFetch<{ ok: boolean; synced: number; checked_rows?: number; status: string }>(
      '/api/orders/sync-sheet',
      { method: 'POST' },
    ),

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

  listSyncLogs: () => apiFetch<{ logs: SyncLogRecord[] }>('/api/settings/sync-logs'),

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

  syncM18ToGrainErp: (targetDate: string, includeDriveLive = true) =>
    apiFetch<GrainErpSyncResponse>('/api/m18/sync-erp', {
      method: 'POST',
      body: JSON.stringify({ target_date: targetDate, include_drive_live: includeDriveLive }),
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

  importForecastXlsx: (formData: FormData) =>
    apiFetch<{
      imported: { shop_code: string; year: number; month: number; days_cached: number }
    }>('/api/forecast/import-xlsx', {
      method: 'POST',
      body: formData,
    }),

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

  listSpecialPlans: () =>
    apiFetch<{ plans: SpecialProductionPlan[] }>('/api/production-qty/special-plans'),

  saveSpecialPlan: (payload: {
    id?: number | null
    title: string
    start_date: string
    end_date: string
    overrides: Record<string, Record<string, Record<string, number>>>
    day_templates: Record<string, string>
    note: string
  }) =>
    apiFetch<{ plan: SpecialProductionPlan }>('/api/production-qty/special-plans', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteSpecialPlan: (planId: number) =>
    apiFetch<{ ok: boolean; deleted_id: number }>(`/api/production-qty/special-plans/${planId}`, {
      method: 'DELETE',
    }),

  exportSpecialPlanBlob: async (
    format: 'pdf' | 'xlsx',
    payload: {
      title: string
      start_date: string
      end_date: string
      overrides: Record<string, Record<string, Record<string, number>>>
      day_templates: Record<string, string>
      note: string
      scope?: string
    },
  ): Promise<Blob> => {
    const headers = new Headers({ 'Content-Type': 'application/json' })
    if (devRoleOverride) {
      headers.set('X-Dev-Role', devRoleOverride)
    }
    const url =
      format === 'pdf'
        ? '/api/production-qty/special-plans/export-pdf'
        : '/api/production-qty/special-plans/export-xlsx'
    const res = await fetch(url, {
      method: 'POST',
      headers,
      body: JSON.stringify(payload),
      redirect: 'manual',
    })
    if (res.type === 'opaqueredirect' || res.status === 0) {
      triggerSessionExpiredReload()
    }
    if (!res.ok) {
      const txt = await res.text()
      try {
        const parsed = JSON.parse(txt) as { detail?: unknown }
        if (typeof parsed?.detail === 'string' && parsed.detail.trim()) {
          throw new Error(parsed.detail.trim())
        }
      } catch (e) {
        if (e instanceof Error && e.message && !e.message.startsWith('Unexpected')) {
          throw e
        }
      }
      throw new Error(txt || `HTTP ${res.status}`)
    }
    return res.blob()
  },

  // ---------- Phase 3: Omnichannel AI Unified Inbox ----------
  getInboxMeta: () => apiFetch<InboxMetaResponse>('/api/inbox/meta'),

  listInboxThreads: (params: {
    channel?: string
    status?: string
    paymentProofOnly?: boolean
    q?: string
    sort?: 'desc' | 'asc'
  }) => {
    const sp = new URLSearchParams()
    if (params.channel) sp.set('channel', params.channel)
    if (params.status) sp.set('status', params.status)
    if (params.paymentProofOnly) sp.set('payment_proof_only', 'true')
    if (params.q) sp.set('q', params.q)
    if (params.sort) sp.set('sort', params.sort)
    return apiFetch<InboxThreadsResponse>(`/api/inbox/threads?${sp.toString()}`)
  },

  getInboxThread: (threadId: number) =>
    apiFetch<InboxThreadDetailResponse>(`/api/inbox/threads/${threadId}`),

  patchInboxThread: (
    threadId: number,
    payload: { status?: string; is_payment_proof?: boolean; assigned_to?: string },
  ) =>
    apiFetch<{ thread: unknown }>(`/api/inbox/threads/${threadId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  dismissInboxThread: (threadId: number, blockScope: 'dismiss_only' | 'email' | 'domain') =>
    apiFetch<{ removed_threads: number; blocked_pattern: string; blocked_type: string }>(
      `/api/inbox/threads/${threadId}/dismiss`,
      {
        method: 'POST',
        body: JSON.stringify({ block_scope: blockScope }),
      },
    ),

  replyInboxThread: (
    threadId: number,
    payload: {
      body_text: string
      from_alias?: string
      ai_draft_used?: boolean
      resolve_thread?: boolean
      save_as_style_sample?: boolean
      record_only?: boolean
    },
  ) =>
    apiFetch<{ message: unknown; delivered_via: string }>(`/api/inbox/threads/${threadId}/reply`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  generateThreadAiDraft: (threadId: number, payload: { tone: string; extra_note?: string }) =>
    apiFetch<AiDraftResponse>(`/api/inbox/threads/${threadId}/ai-draft`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  generateScratchpadDraft: (payload: {
    customer_text: string
    channel?: string
    tone?: string
    customer_name?: string
    customer_phone?: string
    customer_email?: string
    extra_note?: string
  }) =>
    apiFetch<AiDraftResponse>('/api/inbox/scratchpad-draft', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  confirmPaymentProof: (threadId: number, shopifyOrderId: string) =>
    apiFetch<{
      order: OrderRecord
      sheet_sync?: { synced: boolean; status: string; detail?: string } | null
      confirmation_draft: string
    }>(`/api/inbox/threads/${threadId}/confirm-payment`, {
      method: 'POST',
      body: JSON.stringify({ shopify_order_id: shopifyOrderId, sync_to_sheet: true }),
    }),

  analyzePaymentProofAttachment: (messageId: string, attachmentId: string, mimeType: string) =>
    apiFetch<{ analyzed: boolean; detail?: string; result?: Record<string, unknown> }>(
      `/api/inbox/attachments/${encodeURIComponent(messageId)}/${encodeURIComponent(
        attachmentId,
      )}/analyze?mime_type=${encodeURIComponent(mimeType)}`,
      { method: 'POST' },
    ),

  analyzeCachedMediaAttachment: (filename: string, mimeType: string) =>
    apiFetch<{ analyzed: boolean; detail?: string; result?: Record<string, unknown> }>(
      `/api/inbox/media/${encodeURIComponent(filename)}/analyze?mime_type=${encodeURIComponent(mimeType)}`,
      { method: 'POST' },
    ),

  syncGmailInbox: () =>
    apiFetch<{
      synced: number
      skipped_junk?: number
      purged_existing?: number
      auto_resolved?: number
      status: string
      detail?: string
    }>('/api/inbox/gmail/sync', {
      method: 'POST',
    }),

  syncMetaInbox: () =>
    apiFetch<{
      status: string
      page_name?: string
      ig_username?: string
      messenger_threads: number
      instagram_threads: number
      messages_synced: number
      auto_resolved?: number
      warnings?: string[]
      detail?: string
    }>('/api/inbox/meta/sync', { method: 'POST' }),

  syncWhatsappContacts: () =>
    apiFetch<{
      updated: number
      checked: number
      ycloud_contacts_fetched: number
      from_ycloud: number
      from_shopify: number
      from_messages: number
      purged_unsupported_threads?: number
      purged_unsupported_msgs?: number
      ycloud_error?: string
      status: string
    }>('/api/inbox/whatsapp/sync-contacts', {
      method: 'POST',
    }),

  importWhatsappContacts: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return apiFetch<{
      contacts_imported: number
      threads_updated: number
      total_saved_contacts: number
      status: string
    }>('/api/inbox/whatsapp/import-contacts', {
      method: 'POST',
      body: fd,
    })
  },

  disconnectGmail: () =>
    apiFetch<{ disconnected: boolean; cleared_threads: number }>('/api/inbox/gmail/disconnect?clear_threads=true', {
      method: 'POST',
    }),

  learnGmailStyle: (senderFilter = '') => {
    const sp = new URLSearchParams({ reset_existing: 'true' })
    if (senderFilter.trim()) sp.set('sender_filter', senderFilter.trim())
    return apiFetch<{
      learned: number
      scanned?: number
      skipped_non_staff?: number
      sender_filter?: string
      status: string
    }>(`/api/inbox/gmail/learn-style?${sp.toString()}`, { method: 'POST' })
  },

  learnWhatsappStyle: () =>
    apiFetch<{
      learned: number
      scanned_threads: number
      scanned_messages?: number
      skipped_internal?: number
      ai_curated?: boolean
      status: string
    }>('/api/inbox/whatsapp/learn-style?reset_existing=true', {
      method: 'POST',
    }),

  preDraftOpenThreads: (channel = 'all') =>
    apiFetch<{ drafted: number; failed: number; checked: number; status: string }>(
      `/api/inbox/threads/pre-draft?channel=${encodeURIComponent(channel)}`,
      { method: 'POST' },
    ),

  getGmailAuthUrl: () => apiFetch<{ auth_url: string }>('/api/inbox/gmail/auth-url'),

  createManualThread: (payload: {
    channel: string
    customer_name: string
    customer_email?: string
    customer_phone?: string
    subject?: string
    body_text: string
  }) =>
    apiFetch<{ thread_id: number }>('/api/inbox/threads/manual', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listKbEntries: (q = '') =>
    apiFetch<{ entries: KbEntry[] }>(`/api/inbox/kb${q ? `?q=${encodeURIComponent(q)}` : ''}`),

  saveKbEntry: (payload: {
    id?: number | null
    category: string
    title: string
    shortcut?: string
    content_zh: string
    content_en?: string
    tags?: string
    enabled?: boolean
  }) =>
    apiFetch<{ entry: KbEntry }>('/api/inbox/kb', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  deleteKbEntry: (id: number) =>
    apiFetch<{ deleted: number }>(`/api/inbox/kb/${id}`, { method: 'DELETE' }),

  syncKbSheet: () =>
    apiFetch<{ synced: number; status: string; sheet_title?: string }>('/api/inbox/kb/sync-sheet', {
      method: 'POST',
    }),

  listShopifyProducts: (q = '') =>
    apiFetch<{ products: ShopifyProductRecord[] }>(
      `/api/inbox/products${q ? `?q=${encodeURIComponent(q)}` : ''}`,
    ),

  syncShopifyProducts: () =>
    apiFetch<{ synced: number; status: string }>('/api/inbox/products/sync', { method: 'POST' }),

  importProductCatalog: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return apiFetch<{ imported: number; engine: string; filename: string; status: string }>(
      '/api/inbox/products/import-catalog',
      {
        method: 'POST',
        body: fd,
      },
    )
  },

  deleteProduct: (productId: string) =>
    apiFetch<{ deleted: string }>(`/api/inbox/products/${encodeURIComponent(productId)}`, {
      method: 'DELETE',
    }),

  listStyleSamples: (channel = 'all') =>
    apiFetch<{
      samples: StyleSampleRecord[]
      counts?: { all: number; whatsapp: number; gmail: number }
    }>(`/api/inbox/style-samples?channel=${encodeURIComponent(channel)}`),

  addStyleSample: (payload: {
    channel?: string
    customer_snippet?: string
    staff_reply: string
    staff_name?: string
    language?: string
  }) =>
    apiFetch<{ sample: StyleSampleRecord }>('/api/inbox/style-samples', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deleteStyleSample: (id: number) =>
    apiFetch<{ deleted: number }>(`/api/inbox/style-samples/${id}`, { method: 'DELETE' }),

  importStyleMbox: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return apiFetch<{ imported: number; scanned: number; status: string }>(
      '/api/inbox/style-samples/import-mbox',
      {
        method: 'POST',
        body: fd,
      },
    )
  },

  // ---------- v0.8.0 AI Ops Watchdog ----------
  getWatchdogLatest: () => apiFetch<WatchdogLatestResponse>('/api/watchdog/latest'),

  runWatchdog: (includeAi = true) =>
    apiFetch<WatchdogLatestResponse>(`/api/watchdog/run?include_ai=${includeAi ? 'true' : 'false'}`, {
      method: 'POST',
    }),

  healWatchdogFinding: (findingId: number) =>
    apiFetch<{
      healed: boolean
      finding_id: number
      sheet_sync?: { synced: boolean; status: string; row?: number; detail?: string }
    }>(`/api/watchdog/findings/${findingId}/heal`, { method: 'POST' }),

  dismissWatchdogFinding: (findingId: number) =>
    apiFetch<{ dismissed: boolean; finding_id: number }>(
      `/api/watchdog/findings/${findingId}/dismiss`,
      { method: 'POST' },
    ),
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
