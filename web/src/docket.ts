const eastern = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})
const long = new Intl.DateTimeFormat('en-US', {
  month: 'long',
  day: 'numeric',
  year: 'numeric',
  timeZone: 'UTC',
})

/** Format a calendar date such as 2026-07-13 without shifting it between time zones. */
export const formatDay = (day: string) => long.format(new Date(`${day}T00:00:00Z`))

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
