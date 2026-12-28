const eastern = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})
const format = (month: 'long' | 'short', year?: 'numeric') =>
  new Intl.DateTimeFormat('en-US', { month, day: 'numeric', year, timeZone: 'UTC' })
const dayStyles = {
  long: format('long', 'numeric'),
  short: format('short', 'numeric'),
  // Chart axes, where the year is left out.
  axis: format('short'),
}

/**
 * Format a calendar date such as 2026-07-13 without shifting it between time zones. Anything else is
 * returned unchanged.
 */
export function formatDay(day: string, style: keyof typeof dayStyles = 'long') {
  const date = new Date(`${day}T00:00:00Z`)
  return /^\d{4}-\d{2}-\d{2}$/.test(day) &&
    !Number.isNaN(date.getTime()) &&
    date.toISOString().startsWith(day)
    ? dayStyles[style].format(date)
    : day
}

/** The visible name of a date filter. Its stored value and links keep ISO dates. */
export function dateFilterLabel(field: string, from: string, to = from) {
  const range = formatDay(from, 'short') + (from === to ? '' : ` to ${formatDay(to, 'short')}`)
  return `${field === 'posted' ? 'Posted' : 'Received'} ${range}`
}

/** Make the ISO dates inside generated text, such as a snapshot's description, readable. */
export const readableDates = (text: string) =>
  text.replace(/\b\d{4}-\d{2}-\d{2}\b/g, (day) => formatDay(day, 'short'))

/** The Eastern calendar date of an API timestamp, or undefined when it is not a time. */
export function easternDay(timestamp: unknown) {
  const time = typeof timestamp === 'string' ? Date.parse(timestamp) : NaN
  return Number.isFinite(time) ? eastern.format(time) : undefined
}

/** Comment periods end at 11:59 pm Eastern on their closing date. */
export function commentPeriod(commentEnd: string, now = new Date()) {
  const closed = eastern.format(now) > commentEnd
  return `Comments ${closed ? 'closed' : 'close'} ${formatDay(commentEnd)}`
}
