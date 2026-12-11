import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BrowserRouter,
  Link,
  Navigate,
  Route,
  Routes,
  useLocation,
} from 'react-router-dom'
import {
  BarChart3,
  FileSpreadsheet,
  Inbox,
  LayoutDashboard,
  Menu,
  Package,
  Search,
  Settings,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { api, getDevRoleOverride, setDevRoleOverride } from './api'
import { CommandSearch } from './components/CommandSearch'
import { OrderDrawer } from './components/OrderDrawer'
import { ComingSoonPage } from './pages/ComingSoonPage'
import { Dashboard } from './pages/Dashboard'
import { OrdersPage } from './pages/OrdersPage'
import { SettingsPage } from './pages/SettingsPage'
import type { OrderRecord, UserRole } from './types'

function Shell() {
  const qc = useQueryClient()
  const location = useLocation()
  const [refDate, setRefDate] = useState('')
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [devRole, setDevRole] = useState<UserRole | ''>(getDevRoleOverride())

  const { data: me, isLoading, isError, error } = useQuery({
    queryKey: ['me', devRole],
    queryFn: api.getMe,
    retry: false,
  })

  const { data: dash } = useQuery({
    queryKey: ['dashboard', refDate],
    queryFn: () => api.getDashboard(refDate || undefined),
    enabled: Boolean(me),
  })

  // Global Ctrl+K / Cmd+K quick search
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearchOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  if (isError) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F7F4EF] px-4">
        <div className="max-w-sm w-full rounded-3xl border border-[#E7E1D8] bg-white p-8 text-center shadow-sm">
          <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-rose-50 text-rose-600 font-bold text-lg">
            !
          </div>
          <h1 className="text-lg font-bold text-stone-900">沒有權限</h1>
          <p className="mt-2 text-xs text-stone-500 leading-relaxed">
            你的公司帳號目前未獲授權使用 GrainCS Hub。請聯絡管理員將你的電郵加入權限名單。
          </p>
          {error instanceof Error && (
            <p className="mt-3 text-[11px] font-mono text-stone-400 break-all">{error.message}</p>
          )}
        </div>
      </div>
    )
  }

  if (isLoading || !me) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#FAF8F5] text-stone-500 text-sm">
        載入系統中…
      </div>
    )
  }

  const isKitchenOnly = me.user.role === 'production' || me.user.role === 'shop'

  type NavItem = {
    to: string
    label: string
    icon: typeof LayoutDashboard
    badge?: number
    tag?: string
  }
  type NavSection = { title: string; items: NavItem[] }

  const navSections: NavSection[] = isKitchenOnly
    ? [
        {
          title: '日常',
          items: [{ to: '/orders', label: 'Shopify 訂單', icon: Package, badge: dash?.counts.today }],
        },
      ]
    : [
        {
          title: '日常',
          items: [
            { to: '/', label: '營運總覽', icon: LayoutDashboard },
            { to: '/orders', label: 'Shopify 訂單', icon: Package, badge: dash?.counts.today },
            { to: '/inbox', label: 'AI 統一收件箱', icon: Inbox, tag: 'P3' },
          ],
        },
        {
          title: '出貨與生產',
          items: [
            { to: '/m18', label: 'M18 每日匯出', icon: FileSpreadsheet, tag: 'P2' },
            { to: '/forecast', label: '生產預測工作室', icon: BarChart3, tag: 'P2' },
            { to: '/production-qty', label: '分店熟包落貨表', icon: SlidersHorizontal, tag: 'P2' },
          ],
        },
        {
          title: '系統',
          items: [{ to: '/settings', label: 'SKU 與設定', icon: Settings }],
        },
      ]

  const allNavItems = navSections.flatMap((s) => s.items)

  const handleSelectOrder = (order: OrderRecord) => {
    setSelectedOrderId(order.shopify_order_id)
  }

  const handleSwitchDevRole = (next: UserRole | '') => {
    setDevRoleOverride(next)
    setDevRole(next)
    qc.invalidateQueries()
  }

  return (
    <div className="min-h-screen flex bg-[#FAF8F5] text-stone-900">
      {/* Desktop Left Sidebar — Matched to GrainHR Brand Family */}
      <aside className="hidden md:flex md:w-64 md:flex-col border-r border-[#E7E1D8] bg-white sticky top-0 h-screen">
        <div className="px-5 pt-5 pb-4">
          {me.company.has_logo ? (
            <div className="space-y-1.5">
              <img
                src="/api/brand/logo"
                alt={me.company.short_name}
                className="h-11 w-auto max-w-full object-contain object-left select-none"
              />
              <div className="text-[11px] font-semibold tracking-wider text-stone-400 uppercase pl-0.5">
                {me.company.short_name}
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-2.5">
              <img
                src="/icon-192.svg"
                alt={me.company.short_name}
                className="h-9 w-9 rounded-xl shadow-xs shrink-0"
              />
              <div className="font-bold text-base text-stone-900 tracking-tight">
                {me.company.short_name}
              </div>
            </div>
          )}

          <button
            type="button"
            onClick={() => setSearchOpen(true)}
            className="mt-4 w-full flex items-center justify-between rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs text-stone-500 hover:border-amber-400 hover:text-stone-800 transition-colors"
          >
            <span className="inline-flex items-center gap-2">
              <Search className="h-3.5 w-3.5 text-stone-400" />
              快速搜尋訂單…
            </span>
            <kbd className="rounded-md bg-white px-1.5 py-0.5 text-[10px] font-semibold text-stone-400 border border-[#E7E1D8]">
              Ctrl K
            </kbd>
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto px-3 py-2 space-y-5">
          {navSections.map((section) => (
            <div key={section.title}>
              <div className="px-3 mb-1.5 text-xs font-semibold text-stone-400">
                {section.title}
              </div>
              <div className="space-y-0.5">
                {section.items.map((item) => {
                  const Icon = item.icon
                  const active =
                    item.to === '/'
                      ? location.pathname === '/'
                      : location.pathname.startsWith(item.to)
                  return (
                    <Link
                      key={item.to}
                      to={item.to}
                      className={`flex items-center justify-between rounded-xl px-3 py-2.5 text-sm font-medium transition-colors ${
                        active
                          ? 'bg-[#F3ECE1] text-stone-900 font-semibold'
                          : 'text-stone-600 hover:bg-[#FAF8F5] hover:text-stone-900'
                      }`}
                    >
                      <span className="inline-flex items-center gap-2.5">
                        <Icon className={`h-4 w-4 ${active ? 'text-stone-900' : 'text-stone-400'}`} />
                        <span>{item.label}</span>
                      </span>
                      {item.badge !== undefined && (
                        <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-900 tabular-nums">
                          {item.badge}
                        </span>
                      )}
                      {item.tag && (
                        <span className="rounded-md bg-stone-100 px-1.5 py-0.5 text-[10px] font-bold text-stone-400">
                          {item.tag}
                        </span>
                      )}
                    </Link>
                  )
                })}
              </div>
            </div>
          ))}
        </nav>

        {/* User Footer + Local Dev Role Switcher */}
        <div className="border-t border-stone-100 p-4 space-y-2.5">
          {me.user.is_dev_mode && (
            <div className="rounded-xl bg-amber-50/80 border border-amber-200/70 p-2.5">
              <div className="text-[10px] font-bold uppercase tracking-wider text-amber-800 mb-1">
                本地開發預覽權限
              </div>
              <select
                value={devRole || me.user.role}
                onChange={(e) => handleSwitchDevRole(e.target.value as UserRole)}
                className="w-full rounded-lg border border-amber-200 bg-white px-2 py-1 text-xs font-semibold text-stone-800 focus:outline-none"
              >
                <option value="admin">Admin (管理員)</option>
                <option value="cs">CS (客服員工)</option>
                <option value="production">Production (廚房/門市 PWA)</option>
              </select>
            </div>
          )}
          <div className="flex items-center justify-between text-xs">
            <div className="min-w-0">
              <div className="font-semibold text-stone-800 truncate">{me.user.name}</div>
              <div className="text-stone-400 truncate">{me.user.email}</div>
            </div>
            <span className="rounded-md bg-stone-100 px-2 py-0.5 font-semibold uppercase text-[10px] text-stone-600">
              {me.user.role}
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Mobile Top Bar */}
        <header className="md:hidden sticky top-0 z-20 flex items-center justify-between border-b border-stone-200 bg-white/95 backdrop-blur-md px-4 py-3">
          <div className="flex items-center gap-2.5 min-w-0">
            {me.company.has_logo ? (
              <img
                src="/api/brand/logo"
                alt={me.company.short_name}
                className="h-8 w-auto object-contain object-left shrink-0"
              />
            ) : (
              <img
                src="/icon-192.svg"
                alt={me.company.short_name}
                className="h-7 w-7 rounded-lg shrink-0"
              />
            )}
            <span className="font-semibold text-xs text-stone-500 truncate">{me.company.short_name}</span>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              className="rounded-lg p-2 text-stone-600 hover:bg-stone-100"
              aria-label="搜尋"
            >
              <Search className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setMobileMenuOpen((v) => !v)}
              className="rounded-lg p-2 text-stone-600 hover:bg-stone-100"
              aria-label="選單"
            >
              {mobileMenuOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
            </button>
          </div>
        </header>

        {/* Mobile Drawer Menu */}
        {mobileMenuOpen && (
          <div className="md:hidden border-b border-stone-200 bg-white px-4 py-3 space-y-1">
            {allNavItems.map((item) => {
              const Icon = item.icon
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  onClick={() => setMobileMenuOpen(false)}
                  className="flex items-center justify-between rounded-xl px-3 py-2 text-sm font-medium text-stone-700 hover:bg-amber-50"
                >
                  <span className="inline-flex items-center gap-2">
                    <Icon className="h-4 w-4 text-amber-700" />
                    {item.label}
                  </span>
                  {item.tag && <span className="text-[10px] text-stone-400">{item.tag}</span>}
                </Link>
              )
            })}
          </div>
        )}

        <main className="flex-1 mx-auto w-full max-w-7xl px-4 sm:px-6 lg:px-8 py-6">
          <Routes>
            <Route
              path="/"
              element={
                isKitchenOnly ? (
                  <Navigate to="/orders" replace />
                ) : (
                  <Dashboard
                    me={me}
                    refDate={refDate}
                    onRefDateChange={setRefDate}
                    onSelectOrder={handleSelectOrder}
                  />
                )
              }
            />
            <Route
              path="/orders"
              element={
                <OrdersPage
                  me={me}
                  refDate={refDate}
                  onRefDateChange={setRefDate}
                  onSelectOrder={handleSelectOrder}
                />
              }
            />
            <Route path="/settings" element={<SettingsPage />} />
            <Route
              path="/m18"
              element={
                <ComingSoonPage
                  title="M18 每日出貨表轉換中心"
                  phase="Phase 2 — 下一步開發"
                  description="自動讀取 5 間分店 × 3 大類別（麵包 / 甜品 / 雜貨）每月出貨 Google Sheet，一鍵檢查漏填鎖貨與未知 SKU，並原汁原味匯出 M18 單日 CSV。"
                  bullets={[
                    '5×3 每日健康狀態矩陣（綠 / 黃警示 / 紅漏頁）',
                    '一鍵打包單日分頁原格式 CSV ZIP，直接上傳 M18',
                    '內建已上傳打卡紀錄，防止漏傳或重複上傳',
                  ]}
                />
              }
            />
            <Route
              path="/forecast"
              element={
                <ComingSoonPage
                  title="生產預測工作室 (升級版 prod_cal)"
                  phase="Phase 2 — 下一步開發"
                  description="無須再手動修改 Python 網址與日期！歷史銷售自動快取於本地 SQLite，5 間分店多月份預測 0.3 秒內完成。"
                  bullets={[
                    '視覺化介面管理組合分拆規則（CB03–CB06、曲奇蛋撻 6 件、-BC/-S）',
                    '互動對比「目前標準出貨量 vs 建議生產量」並標記長期完售品項',
                    '一鍵匯出 Excel 至 Production_Prediction 資料夾或直接推送至落貨表',
                  ]}
                />
              }
            />
            <Route
              path="/production-qty"
              element={
                <ComingSoonPage
                  title="分店熟包落貨表管理 + 媽媽指示 AI 解析"
                  phase="Phase 2 — 下一步開發"
                  description="直接讀寫《分店熟包落貨表_v3》，貼上媽媽 WhatsApp 指示即自動解析成變更對照表，同步預覽各分店《麵團數量表》變動。"
                  bullets={[
                    '支援按分店檢視、跨 5 間分店單品橫向對比、熟包與明太子蒜球分頁',
                    '只寫入數值儲存格與生效日期，100% 保護所有 SUMIF / INDEX 麵團公式',
                    '每次更改完整寫入稽核日誌，支援一鍵還原 (Undo)',
                  ]}
                />
              }
            />
            <Route
              path="/inbox"
              element={
                <ComingSoonPage
                  title="全渠道統一收件箱 + AI 客服助理"
                  phase="Phase 3 — 規劃就緒"
                  description="整合 Gmail、WhatsApp Business (Coexistence 保留手機 App)、Instagram DM 與 Facebook Messenger，右側自動顯示客人 Shopify 訂單紀錄。"
                  bullets={[
                    `自動偵測廣東話書面語 / 英文，結合 ${me.company.name} 產品目錄與實時訂單生成草稿`,
                    '一鍵微調語氣（更親切 / 更簡短 / 轉英文 / 附分店地址）',
                    'Phase 4 支援非辦公時間安全常見問題自動回覆，投訴/退款自動標紅交由人工',
                  ]}
                />
              }
            />
            <Route path="*" element={<Navigate to={isKitchenOnly ? '/orders' : '/'} replace />} />
          </Routes>
        </main>
      </div>

      <OrderDrawer
        orderId={selectedOrderId}
        shops={me.shops}
        userRole={me.user.role}
        onClose={() => setSelectedOrderId(null)}
      />

      <CommandSearch
        open={searchOpen}
        onClose={() => setSearchOpen(false)}
        onSelectOrder={handleSelectOrder}
      />
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <Shell />
    </BrowserRouter>
  )
}
