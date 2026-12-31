export type UserRole = 'admin' | 'cs' | 'production' | 'shop'

export interface ShopMeta {
  code: string
  label: string
  color: string
}

export interface MeResponse {
  user: {
    email: string
    name: string
    role: UserRole
    is_dev_mode: boolean
  }
  company: {
    name: string
    short_name: string
    instruction_source_label?: string
    has_logo?: boolean
    logo_version?: string
    timezone: string
    shopify_store_domain: string
  }
  shops: ShopMeta[]
  integrations: {
    shopify_admin: boolean
    shopify_webhook: boolean
    appsheet_sheet_mirror: boolean
    google_calendar: boolean
    zapiet_api: boolean
    shipping_drive?: boolean
    production_qty_sheet?: boolean
    gemini_ai?: boolean
    gmail_inbox?: boolean
    meta_inbox?: boolean
    whatsapp_inbox?: boolean
  }
}

export interface OrderRecord {
  shopify_order_id: string
  order_name: string
  order_number_int: number
  pickup_date: string
  time_slot: string
  fulfillment_method: string
  shop_code: string
  shop_label: string
  raw_shop: string
  sku_csv: string
  item_csv: string
  qty_csv: string
  item_count: number
  total_units: number
  display_items: string
  birthday_plate: string
  customer_note: string
  internal_note: string
  dispatch_shop: string
  payment_status: string
  fulfillment_status: string
  kitchen_checked: boolean
  kitchen_checked_by: string
  kitchen_checked_at: string
  is_large_order: boolean
  has_mooncake: boolean
  has_mooncake_and_cake: boolean
  customer_name: string
  customer_phone: string
  customer_email: string
  delivery_address: string
  zapiet_raw_tag: string
  order_group: string
  manual_overrides: string[]
  has_manual_override: boolean
  shopify_conflicts: Record<string, { cs: string; shopify: string }>
  post_prep_change_alert: boolean
  needs_check_reasons: string
  sheet_synced_at: string
  order_channel?: string
  created_by_staff?: string
  updated_at: string
  has_inbox_contact?: boolean
  inbox_channels?: string[]
}

export interface OrderItem {
  id: number
  sku: string
  title_en: string
  title_zh: string
  quantity: number
}

export interface SkuTotal {
  sku: string
  title_en: string
  title_zh: string
  total_qty: number
  order_count: number
}

export type OrderSlice = 'today' | 'tomorrow' | 'upcoming' | 'unpaid' | 'all'

export interface OrdersListResponse {
  slice: OrderSlice
  reference_date: string
  total: number
  orders: OrderRecord[]
  sku_totals: SkuTotal[]
}

export interface OrderContactRecord {
  channel: 'gmail' | 'whatsapp'
  actor_email: string
  created_at: string
  via: string
  preview: string
}

export interface LinkedInboxMessage {
  id: number
  direction: 'in' | 'out' | string
  sender_name: string
  body_text: string
  attachments?: InboxAttachment[]
  created_at: string
}

export interface LinkedInboxThread {
  id: number
  channel: string
  status: string
  customer_name: string
  last_message_at: string
  last_message_preview: string
  media_count?: number
  messages: LinkedInboxMessage[]
}

export interface OrderHistoryChange {
  field: string
  label: string
  before: string
  after: string
}

export interface OrderHistoryEntry {
  id: string
  source: 'graincs' | 'sheet' | 'shopify_webhook' | 'shopify_event' | 'zapiet' | string
  actor: string
  actor_email: string
  action: string
  summary: string
  changes: OrderHistoryChange[]
  created_at: string
}

export interface OrderHistoryResponse {
  order_id: string
  order_name: string
  shopify_events_loaded: boolean
  entries: OrderHistoryEntry[]
}

export interface OrderDetailResponse {
  order: OrderRecord
  items: OrderItem[]
  shopify_admin_url: string
  gcal_preview: {
    summary: string
    description: string
    colorId: string
    start: { date?: string }
  }
  zapiet_sync_row_preview: (string | number)[]
  contact_history?: OrderContactRecord[]
  whatsapp_direct_ready?: boolean
  whatsapp_thread_id?: number | null
  linked_inbox_threads?: LinkedInboxThread[]
}

export interface DashboardSummary {
  reference_date: string
  tomorrow_date: string
  latest_order_date: string
  counts: {
    today: number
    tomorrow: number
    upcoming: number
    unpaid: number
    all: number
    today_checked: number
    upcoming_large: number
    upcoming_mooncake_cake: number
    needs_check: number
    needs_check_all: number
  }
  next_7_days: { date: string; orders: number; units: number }[]
  upcoming_by_shop: { shop_code: string; shop_label: string; order_count: number }[]
  recent_syncs: {
    job_name: string
    status: string
    records_processed: number
    detail: string
    created_at: string
  }[]
  m18_today?: {
    total: number
    downloaded: number
    uploaded: number
  }
  recent_qty_edits?: {
    batch_id: string
    actor_email: string
    instruction_note: string
    rolled_back: number
    created_at: string
    cell_count: number
  }[]
}

// ---------- Phase 2: Module 3 (M18 Daily Exporter) ----------
export interface M18Warning {
  severity: 'error' | 'warning' | 'info'
  code: string
  message: string
}

export interface M18MatrixCell {
  shop_code: string
  shop_label: string
  category: string
  category_label: string
  target_date: string
  tab_name: string
  status: 'pending' | 'downloaded' | 'uploaded'
  updated_by: string
  updated_at: string
  sheet_id: string
  sheet_name: string
  sheet_gid: string
  web_view_link: string
  available: boolean
  row_count: number
  total_sold: number
  total_sales: number
  warnings: M18Warning[]
  health: 'ok' | 'warning' | 'error' | 'missing'
}

export interface M18MatrixResponse {
  target_date: string
  day_tab: string
  drive_ready: boolean
  drive_error: string
  m18_portal_url: string
  grainerp_ready?: boolean
  shops: { code: string; label: string }[]
  categories: { code: string; label: string }[]
  summary: {
    total: number
    available: number
    healthy: number
    warnings: number
    errors: number
    downloaded: number
    uploaded: number
    total_sales: number
  }
  cells: M18MatrixCell[]
}

export interface GrainErpSyncResponse {
  ok: boolean
  close_date: string
  data_origin: string
  lines_sent: number
  summary: {
    shops: string[]
    line_count: number
    total_sold: number
    total_wastage: number
    total_sales_hkd: number
  }
  erp_response: {
    id: number
    close_date: string
    total_net_sales_hkd: number
    variance_hkd: number
  }
}

// ---------- Phase 2: Module 4 (Production Forecast Studio) ----------
export interface ForecastRule {
  id: number
  rule_type: 'name_merge' | 'suffix_merge' | 'combo_split'
  source_match: string
  target_skus: string[]
  multiplier: number
  enabled: boolean
  note: string
  updated_at: string
}

export interface CachedMonthRecord {
  shop_code: string
  category: string
  year: number
  month: number
  sheet_name: string
  days_cached: number
  synced_at: string
}

export interface ForecastMetaResponse {
  shops: { code: string; label: string }[]
  categories: { code: string; label: string }[]
  cached_months: CachedMonthRecord[]
  rules: ForecastRule[]
  default_year: number
  default_month: number
  drive_upload_ready: boolean
}

export interface ForecastWeeklyRow {
  product_id: string
  product_name: string
  sell_out_days_count: number
  days: Record<string, number>
  current: Record<string, number | null>
  deltas: Record<string, number | null>
  weekly_total: number
  current_weekly_total: number | null
}

export interface ForecastWeekdayEntry {
  product_id: string
  product_name: string
  avg_available_raw: number
  avg_sold_raw: number
  avg_available: number
  avg_sold: number
  recommended: number
  is_sell_out: boolean
  sell_out_rate: number
  sample_days: number
}

export interface ForecastShopResult {
  shop_code: string
  shop_label: string
  category: string
  category_label: string
  buffer_pct: number
  sell_out_buffer: number
  exclude_dates: string[]
  processed_dates: string[]
  date_min: string
  date_max: string
  days_count: number
  weekly_summary: ForecastWeeklyRow[]
  weekdays: Record<string, ForecastWeekdayEntry[]>
}

export interface ForecastRunResponse {
  category: string
  sync_results: Record<string, unknown>[]
  results: ForecastShopResult[]
  cached_months: CachedMonthRecord[]
}

// ---------- Phase 2: Module 5 (Production Qty Editor + Mom AI) ----------
export interface ProdQtyColumn {
  key: string
  col_letter: string
  col_idx: number
  header: string
  label: string
  is_rain: boolean
  active: boolean
}

export interface ProdQtyCell {
  a1: string
  value: number | null
  raw: string
  locked: boolean
}

export interface ProdQtyProduct {
  row_num: number
  sku: string
  name: string
  dough_name: string
  values: Record<string, number | null>
  cells: Record<string, ProdQtyCell>
  weekly_total: number
}

export interface ProdQtyDoughTotal {
  dough_name: string
  totals: Record<string, number>
  weekly_total: number
}

export interface ProdQtyShopSheet {
  shop_code: string
  shop_label: string
  effective_date: string
  columns: ProdQtyColumn[]
  products: ProdQtyProduct[]
  dough_totals: ProdQtyDoughTotal[]
  formula_locked_cells: string[]
}

export interface BakedDispatchBlock {
  title: string
  start_row: number
  shops: string[]
  items: {
    row_num: number
    name: string
    cells: Record<string, ProdQtyCell>
  }[]
}

export interface MentaikoBlock {
  title: string
  shops: string[]
  items: {
    name: string
    values: Record<string, string>
  }[]
}

export interface ProductionSheetResponse {
  source: string
  sheet_id: string
  sheet_url?: string
  shops: Record<string, ProdQtyShopSheet>
  shop_order: string[]
  baked_dispatch: BakedDispatchBlock[]
  mentaiko: MentaikoBlock[]
  loaded_at: string
  gemini_ready: boolean
  gemini_model?: string
}

export interface SpecialProductionPlan {
  id: number
  title: string
  start_date: string
  end_date: string
  overrides: Record<string, Record<string, Record<string, number>>>
  day_templates: Record<string, string>
  override_count: number
  note: string
  created_by: string
  created_at: string
  updated_at: string
}

export interface ProductionCellEditDiff {
  sheet_tab: string
  cell_a1: string
  sku: string
  product_name: string
  dough_name: string
  day_key: string
  day_label: string
  old_value: number | null
  new_value: number | null
  delta: number
  reason?: string
}

export interface DoughImpactRow {
  shop_code: string
  shop_label: string
  dough_name: string
  day_key: string
  day_label: string
  before: number
  after: number
  delta: number
}

export interface ProductionParseResponse {
  engine: string
  edits: ProductionCellEditDiff[]
  dough_impacts: DoughImpactRow[]
  warnings: string[]
}

export interface ProductionAuditBatch {
  batch_id: string
  actor_email: string
  instruction_note: string
  rolled_back: boolean
  created_at: string
  cell_count: number
  changes: {
    sheet_tab: string
    cell_a1: string
    sku: string
    product_name: string
    day_label: string
    old_value: string
    new_value: string
  }[]
}

// ---------- Phase 3: Omnichannel AI Unified Inbox & Knowledge Base ----------
export interface InboxMetaResponse {
  channels: {
    gmail_oauth_ready: boolean
    gmail_connected: boolean
    gmail_mailboxes: string[]
    meta_connected: boolean
    whatsapp_connected: boolean
    whatsapp_provider?: string
  }
  ai: {
    gemini_ready: boolean
    gemini_model: string
  }
  counts: {
    kb_entries: number
    shopify_products: number
    style_samples: number
  }
  cs_quick_reply_sheet_ready: boolean
}

export interface InboxThread {
  id: number
  channel: 'gmail' | 'whatsapp' | 'instagram' | 'messenger' | string
  external_thread_id: string
  mailbox_tag: string
  subject: string
  customer_name: string
  customer_email: string
  customer_phone: string
  customer_handle: string
  status: 'open' | 'pending' | 'resolved'
  is_payment_proof: boolean
  matched_order_id: string
  assigned_to: string
  unread_count: number
  last_message_preview: string
  last_message_at: string
  last_inbound_at: string
  ai_draft?: string
  ai_draft_at?: string
  within_24h: boolean
}

export interface InboxAttachment {
  message_id?: string
  attachment_id?: string
  media_id?: string
  url?: string
  source_url?: string
  cached_file?: string
  expired?: boolean
  filename: string
  mime_type: string
  size?: number
}

export interface InboxMessage {
  id: number
  thread_id: number
  external_message_id: string
  direction: 'in' | 'out'
  sender_name: string
  sender_address: string
  body_text: string
  attachments: InboxAttachment[]
  ai_draft_used: boolean
  sent_by: string
  created_at: string
}

export interface InboxMatchedOrder {
  shopify_order_id: string
  order_name: string
  pickup_date: string
  time_slot: string
  fulfillment_method: string
  shop_code: string
  shop_label: string
  display_items: string
  total_units: number
  birthday_plate: string
  payment_status: string
  fulfillment_status: string
  kitchen_checked: number | boolean
  customer_name: string
  customer_phone: string
  customer_email: string
  customer_note: string
  internal_note: string
  is_large_order: number | boolean
}

export interface InboxThreadsResponse {
  threads: InboxThread[]
  counts: {
    all: number
    open: number
    pending: number
    resolved: number
    payment_proof: number
  }
}

export interface InboxThreadDetailResponse {
  thread: InboxThread
  messages: InboxMessage[]
  matched_orders: InboxMatchedOrder[]
}

export interface KbEntry {
  id: number
  category: string
  title: string
  shortcut: string
  content_zh: string
  content_en: string
  tags: string
  source: string
  enabled: number
  updated_at: string
}

export interface ShopifyProductRecord {
  shopify_product_id: string
  handle: string
  title: string
  product_type: string
  tags: string
  body_text: string
  variants: { title: string; sku: string; price: string }[]
  price_range: string
  image_url: string
  status: string
  updated_at: string
}

export interface StyleSampleRecord {
  id: number
  channel: string
  customer_snippet: string
  staff_reply: string
  staff_name: string
  language: string
  created_at: string
}

export interface AiDraftResponse {
  draft: string
  engine: string
  warning?: string
  context_used: {
    kb_count: number
    product_count: number
    order_count: number
    style_count: number
  }
  matched_orders?: InboxMatchedOrder[]
}

export interface SkuRecord {
  sku: string
  name_en: string
  name_zh: string
  category: string
  updated_at: string
}

export interface AuditLogRecord {
  id: number
  actor_email: string
  action: string
  target_type: string
  target_id: string
  before_json: string
  after_json: string
  created_at: string
}

export interface SyncLogRecord {
  id: number
  job_name: string
  status: string
  records_processed: number
  detail: string
  created_at: string
}

export interface WatchdogHeartbeat {
  ok: boolean
  label: string
  last_at: string
}

export interface WatchdogRun {
  id: number
  trigger_source: string
  health_score: number
  summary_zh: string
  ai_engine: string
  duration_ms: number
  created_at: string
  orders_checked: number
  ai_orders_scanned: number
}

export interface WatchdogFinding {
  id: number
  run_id: number
  fingerprint: string
  category: 'sync_drift' | 'channel_health' | 'ai_contradiction' | 'qty_outlier' | 'm18_cutoff' | string
  severity: 'critical' | 'warning' | 'info'
  title: string
  detail: string
  order_id: string
  order_name: string
  thread_id: number | null
  can_auto_heal: boolean
  status: string
  created_at: string
  updated_at: string
}

export interface WatchdogLatestResponse {
  has_run: boolean
  run: WatchdogRun | null
  counts: {
    critical: number
    warning: number
    total: number
  }
  heartbeats: Record<string, WatchdogHeartbeat>
  findings: WatchdogFinding[]
}
