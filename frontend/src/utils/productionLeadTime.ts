/**
 * Bakery production lead-time calculator (Hong Kong time, 13:00 flour-scaling cutoff).
 *
 * - Shop breads / 3/F Dough (5-day cycle):
 *     Day 1 (notify before 13:00): scale flour
 *     Day 2: mix dough, divide, freeze
 *     Day 3: transfer to shop
 *     Day 4: shop make
 *     Day 5: shop bake & sell
 *
 * - 3/F In-house Baked Breads / 熟包 (3-day cycle):
 *     Day 1 (notify before 13:00): scale flour
 *     Day 2: mix dough & bake
 *     Day 3: transfer to shop & sell
 */

export interface LeadTimeStatus {
  hkToday: string
  hkTimeLabel: string
  afterCutoff: boolean
  day1Iso: string
  earliestBakedIso: string // 3-day cycle (Day 1 + 2)
  earliestShopIso: string // 5-day cycle (Day 1 + 4)
}

export function addDaysIso(iso: string, delta: number): string {
  const [y, m, d] = iso.split('-').map(Number)
  const dt = new Date(Date.UTC(y, m - 1, d + delta))
  return `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, '0')}-${String(dt.getUTCDate()).padStart(2, '0')}`
}

export function shortMd(iso: string): string {
  const [, m, d] = iso.split('-').map(Number)
  return `${m}/${d}`
}

export function getProductionLeadTimeStatus(now: Date = new Date()): LeadTimeStatus {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Hong_Kong',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(now)
  const get = (t: string) => parts.find((p) => p.type === t)?.value || '00'
  const hkToday = `${get('year')}-${get('month')}-${get('day')}`
  const hour = Number(get('hour'))
  const minute = get('minute')
  const afterCutoff = hour >= 13
  const day1Iso = afterCutoff ? addDaysIso(hkToday, 1) : hkToday

  return {
    hkToday,
    hkTimeLabel: `${String(hour).padStart(2, '0')}:${minute}`,
    afterCutoff,
    day1Iso,
    earliestBakedIso: addDaysIso(day1Iso, 2), // Day 1 -> Day 2 -> Day 3
    earliestShopIso: addDaysIso(day1Iso, 4), // Day 1 -> Day 2 -> Day 3 -> Day 4 -> Day 5
  }
}

/** Latest date (before 13:00) CS must notify 3/F to hit targetSellIso. */
export function getNotifyDeadlineIso(targetSellIso: string, kind: 'shop' | 'baked'): string {
  return addDaysIso(targetSellIso, kind === 'shop' ? -4 : -2)
}
