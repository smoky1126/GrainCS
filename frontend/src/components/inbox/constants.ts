import {
  CheckCircle2,
  Globe,
  Heart,
  MapPin,
  Sparkles,
  Zap,
} from 'lucide-react'

export const CHANNEL_BADGE: Record<string, { label: string; cls: string }> = {
  gmail: { label: 'Gmail', cls: 'bg-rose-50 text-rose-700 border-rose-200' },
  whatsapp: { label: 'WhatsApp', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  instagram: { label: 'IG DM', cls: 'bg-fuchsia-50 text-fuchsia-700 border-fuchsia-200' },
  messenger: { label: 'FB', cls: 'bg-sky-50 text-sky-700 border-sky-200' },
}

export const TONE_OPTIONS = [
  { id: 'standard', label: '標準草稿', icon: Sparkles },
  { id: 'warmer', label: '更親切', icon: Heart },
  { id: 'shorter', label: '更簡短', icon: Zap },
  { id: 'english', label: '英文', icon: Globe },
  { id: 'with_addresses', label: '附分店資料', icon: MapPin },
  { id: 'payment_confirmed', label: '確認入數', icon: CheckCircle2 },
] as const

export function formatInboxPaymentBadge(status: string): { text: string; cls: string } {
  const up = (status || '').toUpperCase()
  if (up === 'PAID') return { text: '已付款', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' }
  if (up === 'PENDING') return { text: '未付款', cls: 'bg-rose-50 text-rose-700 border-rose-200' }
  if (up === 'REFUNDED') return { text: '已退款', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
  return { text: up || '—', cls: 'bg-stone-100 text-stone-600 border-stone-200' }
}

export function formatShortTimestamp(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) {
    return iso.replace('T', ' ').slice(5, 16)
  }
  const nowYear = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Hong_Kong' }).slice(0, 4)
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Hong_Kong',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(d)
  const get = (t: string) => parts.find((p) => p.type === t)?.value || ''
  const yr = get('year')
  const mo = get('month')
  const da = get('day')
  const hr = get('hour')
  const mi = get('minute')
  if (yr && yr !== nowYear) {
    return `${yr}/${mo}/${da}`
  }
  return `${mo}/${da} ${hr}:${mi}`
}
