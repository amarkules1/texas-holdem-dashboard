export const NFL_WEATHER_API = `${process.env.VUE_APP_REST_ENDPOINT || ''}/api/nfl-weather`
export const ADMIN_SESSION_KEY = 'nfl_weather_admin_pw'

export async function verifyAdminPassword(pw) {
  const res = await fetch(`${NFL_WEATHER_API}/admin/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password: pw }),
  })
  const data = await res.json().catch(() => ({}))
  return { ok: Boolean(res.ok && data.authenticated), message: data.message || 'Invalid password.' }
}

export function getLocalTimeZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'auto'
  } catch {
    return 'auto'
  }
}

export function getLocalTzAbbr() {
  try {
    const parts = new Intl.DateTimeFormat(undefined, { timeZoneName: 'short' }).formatToParts(new Date())
    return parts.find((p) => p.type === 'timeZoneName')?.value || 'Local'
  } catch {
    return 'Local'
  }
}

function parseIsoDate(iso) {
  if (!iso) return null
  const str = String(iso).trim()
  const normalized = /([zZ]|[+-]\d{2}:?\d{2})$/.test(str) ? str : `${str}Z`
  const d = new Date(normalized)
  return Number.isNaN(d.getTime()) ? null : d
}

export function formatLocalDate(iso, fallback = '—') {
  const d = parseIsoDate(iso)
  if (!d) return fallback || '—'
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }).format(d)
}

export function formatLocalShortDate(iso, fallback = '—') {
  const d = parseIsoDate(iso)
  if (!d) return fallback || '—'
  return new Intl.DateTimeFormat(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
  }).format(d)
}

export function formatLocalTime(iso) {
  const d = parseIsoDate(iso)
  if (!d) return ''
  return new Intl.DateTimeFormat(undefined, {
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  }).format(d)
}

export function formatLocalDateTime(iso, fallback = '—') {
  const d = parseIsoDate(iso)
  if (!d) return fallback
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  }).format(d)
}

export function getForecastLink(lat, lon, hoursToKickoff = null) {
  if (lat === null || lat === undefined || lon === null || lon === undefined) return null
  const latNum = Number(lat)
  const lonNum = Number(lon)
  if (!Number.isFinite(latNum) || !Number.isFinite(lonNum)) return null
  const latStr = latNum.toFixed(3)
  const lonStr = lonNum.toFixed(3)
  const inConus = latNum >= 24 && latNum <= 50 && lonNum >= -125 && lonNum <= -66
  const useHrrr = inConus && hoursToKickoff !== null && hoursToKickoff !== undefined && Number(hoursToKickoff) <= 42
  const model = useHrrr ? 'hrrrConus' : 'gfs'
  const label = useHrrr ? 'Windy (HRRR)' : 'Windy (GFS)'
  return {
    url: `https://www.windy.com/${latStr}/${lonStr}?${model},${latStr},${lonStr},9`,
    label,
    modelName: useHrrr ? 'NOAA HRRR (3km)' : 'NOAA GFS',
  }
}
