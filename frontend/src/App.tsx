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
  Loader2,
  Menu,
  Package,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  ShieldAlert,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { api, getDevRoleOverride, setDevRoleOverride } from './api'
import { CommandSearch } from './components/CommandSearch'
import { OrderDrawer } from './components/OrderDrawer'
import { Dashboard } from './pages/Dashboard'
import { ForecastPage } from './pages/ForecastPage'
import { InboxPage } from './pages/InboxPage'
import { M18Page } from './pages/M18Page'
import { OrdersPage } from './pages/OrdersPage'
import { ProductionQtyPage } from './pages/ProductionQtyPage'
import { SettingsPage } from './pages/SettingsPage'
import type { OrderRecord, UserRole } from './types'

const SIDEBAR_STORAGE_KEY = 'graincs_sidebar_collapsed'

const ROLE_LABELS_ZH: Record<UserRole, string> = {
  admin: '管理員',
  cs: '客服',
  production: '廚房',
  shop: '分店',
}

function readInitialCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

function Shell() {
  const qc = useQueryClient()
  const location = useLocation()
  const [refDate, setRefDate] = useState('')
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(readInitialCollapsed)
  const [devRole, setDevRole] = useState<UserRole | ''>(getDevRoleOverride())

  const { data: me, isLoading, isError, error } = useQuery({
    queryKey: ['me', devRole],
    queryFn: api.getMe,
    retry: false,
  })

  const isKitchenOnly = me ? me.user.role === 'production' || me.user.role === 'shop' : false

  const { data: dash } = useQuery({
    queryKey: ['dashboard', refDate],
    queryFn: () => api.getDashboard(refDate || undefined),
    enabled: Boolean(me),
  })

  const { data: inboxBadge } = useQuery({
    queryKey: ['inbox-threads', 'sidebar-count'],
    queryFn: () => api.listInboxThreads({ status: 'open' }),
    enabled: Boolean(me) && !isKitchenOnly,
    staleTime: 30_000,
  })

  // Global Ctrl+K / Cmd+K quick search & Esc for mobile drawer
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearchOpen((v) => !v)
      } else if (e.key === 'Escape' && mobileMenuOpen) {
        setMobileMenuOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [mobileMenuOpen])

  // Close mobile drawer on route change
  useEffect(() => {
    setMobileMenuOpen(false)
  }, [location.pathname])

  const toggleSidebar = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, next ? '1' : '0')
      } catch {
        // Ignore storage restrictions
      }
      return next
    })
  }

  if (isError) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#FAF8F5] px-4">
        <div className="max-w-sm w-full rounded-2xl border border-[#E7E1D8] bg-white p-7 text-center shadow-sm">
          <div className="mx-auto mb-3.5 flex h-12 w-12 items-center justify-center rounded-2xl bg-rose-50 text-rose-600">
            <ShieldAlert className="h-6 w-6" />
          </div>
          <h1 className="text-lg font-bold text-stone-900">未獲使用權限</h1>
          <p className="mt-2 text-xs text-stone-500 leading-relaxed">
            你的公司帳號目前未在授權名單內。請聯絡管理員將你的公司電郵加入系統設定。
          </p>
          {error instanceof Error && (
            <p className="mt-3 rounded-xl bg-[#FAF8F5] border border-[#E7E1D8] px-3 py-2 text-[11px] font-mono text-stone-400 break-all">
              {error.message}
            </p>
          )}
        </div>
      </div>
    )
  }

  if (isLoading || !me) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-3 bg-[#FAF8F5] text-stone-500 text-sm">
        <Loader2 className="h-5 w-5 animate-spin text-amber-700" />
        <span className="text-xs font-medium text-stone-500">正在載入工作台…</span>
      </div>
    )
  }

  type NavItem = {
    to: string
    label: string
    icon: typeof LayoutDashboard
    badge?: number
    alertCount?: number
  }
  type NavSection = { title: string; items: NavItem[] }

  const openInboxCount = inboxBadge?.counts.open ?? 0
  const needsCheckCount = dash?.counts.needs_check ?? 0

  const navSections: NavSection[] = isKitchenOnly
    ? [
        {
          title: '日常',
          items: [
            {
              to: '/orders',
              label: 'Shopify 訂單',
              icon: Package,
              badge: dash?.counts.today,
            },
          ],
        },
      ]
    : [
        {
          title: '日常',
          items: [
            { to: '/', label: '營運總覽', icon: LayoutDashboard },
            {
              to: '/orders',
              label: 'Shopify 訂單',
              icon: Package,
              badge: dash?.counts.today,
              alertCount: needsCheckCount,
            },
            {
              to: '/inbox',
              label: 'AI 統一收件箱',
              icon: Inbox,
              badge: openInboxCount > 0 ? openInboxCount : undefined,
            },
          ],
        },
        {
          title: '出貨與生產',
          items: [
            { to: '/m18', label: 'M18 每日匯出', icon: FileSpreadsheet },
            { to: '/forecast', label: '生產預測工作室', icon: BarChart3 },
            { to: '/production-qty', label: '分店熟包落貨表', icon: SlidersHorizontal },
          ],
        },
        {
          title: '系統',
          items: [{ to: '/settings', label: 'SKU 與設定', icon: Settings }],
        },
      ]

  const allNavItems = navSections.flatMap((s) => s.items)
  const logoSrc = me.company.logo_version
    ? `/api/brand/logo?v=${me.company.logo_version}`
    : '/api/brand/logo'

  const handleSelectOrder = (order: OrderRecord) => {
    setSelectedOrderId(order.shopify_order_id)
  }

  const handleSwitchDevRole = (next: UserRole | '') => {
    setDevRoleOverride(next)
    setDevRole(next)
    qc.invalidateQueries()
  }

  const isNavActive = (to: string) =>
    to === '/' ? location.pathname === '/' : location.pathname.startsWith(to)

  return (
    <div className="min-h-screen flex bg-[#FAF8F5] text-stone-900">
      {/* Desktop Left Sidebar — GrainHR Brand Family */}
      <aside
        className={`hidden md:flex md:flex-col border-r border-[#E7E1D8] bg-white sticky top-0 h-screen shrink-0 transition-[width] duration-200 ease-out ${
          sidebarCollapsed ? 'w-[72px]' : 'w-60 lg:w-64'
        }`}
      >
        {/* Brand Row */}
        <div
          className={`flex items-center border-b border-[#E7E1D8]/70 h-16 ${
            sidebarCollapsed ? 'justify-center px-2' : 'justify-between px-4'
          }`}
        >
          <Link
            to={isKitchenOnly ? '/orders' : '/'}
            className="flex items-center min-w-0 hover:opacity-85 transition-opacity"
            title="返回首頁"
          >
            {sidebarCollapsed ? (
              <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#E7E1D8] bg-[#FAF8F5]">
                <img
                  src="/favicon.svg?v=4"
                  alt={me.company.short_name}
                  className="h-5 w-5 select-none"
                />
              </span>
            ) : me.company.has_logo ? (
              <img
                src={logoSrc}
                alt={me.company.short_name}
                className="h-9 w-auto max-w-[168px] object-contain object-left select-none"
              />
            ) : (
              <div className="flex items-center gap-2.5">
                <img
                  src="/icon-192.svg"
                  alt={me.company.short_name}
                  className="h-8 w-8 rounded-xl shadow-2xs shrink-0"
                />
                <span className="font-bold text-sm text-stone-900 tracking-tight truncate">
                  {me.company.short_name}
                </span>
              </div>
            )}
          </Link>

          {!sidebarCollapsed && (
            <button
              type="button"
              onClick={toggleSidebar}
              title="收合側邊欄"
              aria-label="收合側邊欄"
              className="rounded-lg p-1.5 text-stone-400 hover:bg-[#FAF8F5] hover:text-stone-700 transition-colors shrink-0"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Search Trigger */}
        <div className={sidebarCollapsed ? 'px-2.5 pt-3 pb-1' : 'px-3 pt-3 pb-1'}>
          {sidebarCollapsed ? (
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              title="快速搜尋 (Ctrl+K)"
              aria-label="快速搜尋"
              className="mx-auto flex h-9 w-9 items-center justify-center rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] text-stone-500 hover:border-amber-400 hover:text-stone-900 transition-colors"
            >
              <Search className="h-4 w-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              className="w-full flex items-center justify-between rounded-xl border border-[#E7E1D8] bg-[#FAF8F5] px-3 py-2 text-xs text-stone-500 hover:border-amber-400/80 hover:text-stone-800 transition-colors"
            >
              <span className="inline-flex items-center gap-2 truncate">
                <Search className="h-3.5 w-3.5 text-stone-400 shrink-0" />
                <span className="truncate">搜尋訂單或頁面…</span>
              </span>
              <kbd className="rounded-md bg-white px-1.5 py-0.5 text-[10px] font-semibold text-stone-400 border border-[#E7E1D8] shrink-0">
                Ctrl K
              </kbd>
            </button>
          )}
        </div>

        {/* Navigation Sections */}
        <nav className="flex-1 overflow-y-auto px-2.5 py-3 space-y-5">
          {navSections.map((section) => (
            <div key={section.title}>
              {!sidebarCollapsed && (
                <div className="px-3 mb-1.5 text-[11px] font-semibold tracking-wide text-stone-400">
                  {section.title}
                </div>
              )}
              <div className="space-y-0.5">
                {section.items.map((item) => {
                  const Icon = item.icon
                  const active = isNavActive(item.to)
                  const hasAlert = Boolean(item.alertCount && item.alertCount > 0)

                  if (sidebarCollapsed) {
                    return (
                      <Link
                        key={item.to}
                        to={item.to}
                        title={
                          hasAlert
                            ? `${item.label}（${item.alertCount} 張待核對）`
                            : item.badge !== undefined
                              ? `${item.label}（${item.badge}）`
                              : item.label
                        }
                        className={`relative mx-auto flex h-10 w-10 items-center justify-center rounded-xl transition-colors ${
                          active
                            ? 'bg-[#F2EADF] text-stone-900'
                            : 'text-stone-500 hover:bg-[#FAF8F5] hover:text-stone-900'
                        }`}
                      >
                        <Icon className="h-[18px] w-[18px]" />
                        {hasAlert ? (
                          <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-rose-500 ring-2 ring-white" />
                        ) : item.badge !== undefined && item.badge > 0 ? (
                          <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-amber-600 ring-2 ring-white" />
                        ) : null}
                      </Link>
                    )
                  }

                  return (
                    <Link
                      key={item.to}
                      to={item.to}
                      className={`group flex items-center justify-between gap-2 rounded-xl px-3 py-2 text-[13px] transition-colors ${
                        active
                          ? 'bg-[#F2EADF] text-stone-900 font-semibold'
                          : 'text-stone-600 font-medium hover:bg-[#FAF8F5] hover:text-stone-900'
                      }`}
                    >
                      <span className="inline-flex items-center gap-2.5 min-w-0">
                        <Icon
                          className={`h-4 w-4 shrink-0 ${
                            active ? 'text-amber-800' : 'text-stone-400 group-hover:text-stone-600'
                          }`}
                        />
                        <span className="truncate">{item.label}</span>
                      </span>

                      <span className="inline-flex items-center gap-1 shrink-0">
                        {hasAlert && (
                          <span
                            title={`${item.alertCount} 張訂單待 CS 核對`}
                            className="rounded-full bg-rose-100 px-1.5 py-0.5 text-[10px] font-bold text-rose-700 tabular-nums"
                          >
                            ! {item.alertCount}
                          </span>
                        )}
                        {item.badge !== undefined && (
                          <span
                            className={`rounded-full px-2 py-0.5 text-[11px] font-bold tabular-nums ${
                              active
                                ? 'bg-amber-700 text-white'
                                : 'bg-[#F5F0E8] text-stone-700'
                            }`}
                          >
                            {item.badge}
                          </span>
                        )}
                      </span>
                    </Link>
                  )
                })}
              </div>
            </div>
          ))}
        </nav>

        {/* User Footer + Expand Control + Dev Role Switcher */}
        <div className="border-t border-[#E7E1D8]/80 p-3 space-y-2.5">
          {sidebarCollapsed ? (
            <button
              type="button"
              onClick={toggleSidebar}
              title="展開側邊欄"
              aria-label="展開側邊欄"
              className="mx-auto flex h-9 w-9 items-center justify-center rounded-xl text-stone-400 hover:bg-[#FAF8F5] hover:text-stone-800 transition-colors"
            >
              <PanelLeftOpen className="h-4 w-4" />
            </button>
          ) : (
            <>
              {me.user.is_dev_mode && (
                <div className="rounded-xl bg-amber-50/70 border border-amber-200/70 p-2.5">
                  <div className="text-[10px] font-bold tracking-wide text-amber-800 mb-1">
                    開發模式 · 權限預覽
                  </div>
                  <select
                    value={devRole || me.user.role}
                    onChange={(e) => handleSwitchDevRole(e.target.value as UserRole)}
                    className="w-full rounded-lg border border-amber-200 bg-white px-2 py-1 text-xs font-semibold text-stone-800 focus:outline-none"
                  >
                    <option value="admin">Admin（管理員）</option>
                    <option value="cs">CS（客服同事）</option>
                    <option value="production">Production（廚房 / 門市）</option>
                  </select>
                </div>
              )}

              <div className="flex items-center justify-between gap-2 px-1">
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-stone-800 truncate">{me.user.name}</div>
                  <div className="text-[11px] text-stone-400 truncate">{me.user.email}</div>
                </div>
                <span className="rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2 py-0.5 text-[10px] font-semibold text-stone-600 shrink-0">
                  {ROLE_LABELS_ZH[me.user.role] || me.user.role}
                </span>
              </div>
            </>
          )}
        </div>
      </aside>

      {/* Main Content Column */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Mobile Top Bar (fixed 56px height so sticky subheaders align cleanly) */}
        <header className="md:hidden sticky top-0 z-20 h-14 flex items-center justify-between border-b border-[#E7E1D8] bg-white/95 backdrop-blur-md px-4">
          <Link
            to={isKitchenOnly ? '/orders' : '/'}
            className="flex items-center gap-2 min-w-0 hover:opacity-85 transition-opacity"
            title="返回首頁"
          >
            {me.company.has_logo ? (
              <img
                src={logoSrc}
                alt={me.company.short_name}
                className="h-8 w-auto object-contain object-left shrink-0"
              />
            ) : (
              <>
                <img
                  src="/icon-192.svg"
                  alt={me.company.short_name}
                  className="h-7 w-7 rounded-lg shrink-0"
                />
                <span className="font-semibold text-sm text-stone-800 truncate">
                  {me.company.short_name}
                </span>
              </>
            )}
          </Link>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              className="rounded-xl p-2 text-stone-600 hover:bg-[#FAF8F5]"
              aria-label="搜尋"
            >
              <Search className="h-4.5 w-4.5" />
            </button>
            <button
              type="button"
              onClick={() => setMobileMenuOpen((v) => !v)}
              className="rounded-xl p-2 text-stone-600 hover:bg-[#FAF8F5]"
              aria-label={mobileMenuOpen ? '關閉選單' : '開啟選單'}
              aria-expanded={mobileMenuOpen}
            >
              {mobileMenuOpen ? <X className="h-4.5 w-4.5" /> : <Menu className="h-4.5 w-4.5" />}
            </button>
          </div>
        </header>

        {/* Mobile Navigation Drawer */}
        {mobileMenuOpen && (
          <div className="md:hidden sticky top-14 z-20 border-b border-[#E7E1D8] bg-white px-4 py-3 shadow-md animate-fade-in space-y-2">
            <div className="space-y-0.5">
              {allNavItems.map((item) => {
                const Icon = item.icon
                const active = isNavActive(item.to)
                return (
                  <Link
                    key={item.to}
                    to={item.to}
                    onClick={() => setMobileMenuOpen(false)}
                    className={`flex items-center justify-between rounded-xl px-3 py-2.5 text-sm transition-colors ${
                      active
                        ? 'bg-[#F2EADF] text-stone-900 font-semibold'
                        : 'text-stone-700 font-medium hover:bg-[#FAF8F5]'
                    }`}
                  >
                    <span className="inline-flex items-center gap-2.5">
                      <Icon className={`h-4 w-4 ${active ? 'text-amber-800' : 'text-stone-400'}`} />
                      {item.label}
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                      {item.alertCount && item.alertCount > 0 ? (
                        <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-bold text-rose-700 tabular-nums">
                          待核對 {item.alertCount}
                        </span>
                      ) : null}
                      {item.badge !== undefined && (
                        <span className="rounded-full bg-[#F5F0E8] px-2 py-0.5 text-[11px] font-bold text-stone-700 tabular-nums">
                          {item.badge}
                        </span>
                      )}
                    </span>
                  </Link>
                )
              })}
            </div>

            <div className="flex items-center justify-between border-t border-[#E7E1D8]/70 pt-2.5 px-1 text-xs">
              <div className="min-w-0">
                <span className="font-semibold text-stone-800">{me.user.name}</span>
                <span className="ml-2 text-stone-400">{me.user.email}</span>
              </div>
              <span className="rounded-lg border border-[#E7E1D8] bg-[#FAF8F5] px-2 py-0.5 text-[10px] font-semibold text-stone-600 shrink-0">
                {ROLE_LABELS_ZH[me.user.role] || me.user.role}
              </span>
            </div>
          </div>
        )}

        <main className="flex-1 mx-auto w-full max-w-[1440px] px-4 sm:px-6 lg:px-8 py-5 sm:py-6">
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
            <Route
              path="/inbox"
              element={
                isKitchenOnly ? (
                  <Navigate to="/orders" replace />
                ) : (
                  <InboxPage onSelectOrder={handleSelectOrder} userRole={me.user.role} />
                )
              }
            />
            <Route
              path="/m18"
              element={isKitchenOnly ? <Navigate to="/orders" replace /> : <M18Page />}
            />
            <Route
              path="/forecast"
              element={isKitchenOnly ? <Navigate to="/orders" replace /> : <ForecastPage />}
            />
            <Route
              path="/production-qty"
              element={
                isKitchenOnly ? (
                  <Navigate to="/orders" replace />
                ) : (
                  <ProductionQtyPage sourceLabel={me.company.instruction_source_label || '管理層'} />
                )
              }
            />
            <Route
              path="/settings"
              element={isKitchenOnly ? <Navigate to="/orders" replace /> : <SettingsPage me={me} />}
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
        isKitchenOnly={isKitchenOnly}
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
