export const NFL_WEATHER_API = `${process.env.VUE_APP_REST_ENDPOINT || ''}/api/nfl-weather`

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

function toLocalYmd(date) {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

export function buildOpenMeteoUrl(lat, lon, kickoffIso = null) {
  if (lat === null || lat === undefined || lon === null || lon === undefined) return null
  const params = new URLSearchParams({
    latitude: Number(lat).toFixed(4),
    longitude: Number(lon).toFixed(4),
    hourly: 'temperature_2m,rain,snowfall,wind_speed_10m',
    temperature_unit: 'fahrenheit',
    wind_speed_unit: 'mph',
    precipitation_unit: 'inch',
    timezone: getLocalTimeZone(),
  })

  const ko = parseIsoDate(kickoffIso)
  if (ko) {
    const daysOut = (ko.getTime() - Date.now()) / 86400000
    if (daysOut >= -5 && daysOut <= 14.5) {
      const endDt = new Date(ko.getTime() + 4 * 3600000)
      params.set('start_date', toLocalYmd(ko))
      params.set('end_date', toLocalYmd(endDt))
    } else {
      params.set('forecast_days', '16')
    }
  } else {
    params.set('forecast_days', '14')
  }

  return `https://open-meteo.com/en/docs?${params.toString().replaceAll('%2C', ',')}`
}
