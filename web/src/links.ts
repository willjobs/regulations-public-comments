import { official } from './references'

/** A click the app may handle itself. Modified clicks keep the browser's new-tab behaviour. */
export function plainClick(event: MouseEvent) {
  return !(
    event.defaultPrevented ||
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey
  )
}

export const analysisHref = (id?: string) =>
  `./?data=snapshot${id ? `&featured=${encodeURIComponent(id)}` : ''}`

export const officialDocument = (id: string) => `${official}/document/${encodeURIComponent(id)}`
