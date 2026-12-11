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
    has_logo?: boolean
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
  updated_at: string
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
