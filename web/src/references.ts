import type { Source } from './contracts'

export const docketPattern = /^[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}(?:-[A-Z]+)?-\d{4,}$/i
export const documentPattern = /^[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{4}(?:-[A-Z]+)?-\d{4,}-\d{4,}$/i
export const commentPattern = documentPattern
export const official = 'https://www.regulations.gov'

export function parseSource(input: string): Source {
  let id = input.trim()
  let route: string | undefined
  if (id.includes('/') || id.includes(':')) {
    const url = new URL(id)
    if (![official, 'https://regulations.gov'].includes(url.origin) || url.username || url.password) {
      throw new Error('Use an HTTPS Regulations.gov docket or document URL.')
    }
    const match = /^\/(docket|document)\/([A-Za-z0-9-]+)\/?$/.exec(url.pathname)
    if (!match) throw new Error('Use a Regulations.gov docket or document URL.')
    route = match[1]
    id = match[2]
  }
  id = id.toUpperCase()
  const kind = documentPattern.test(id) ? 'document' : docketPattern.test(id) ? 'docket' : undefined
  if (!kind || (route && route !== kind))
    throw new Error('Enter a valid docket ID, document ID, or Regulations.gov URL.')
  return {
    id,
    kind,
    docket: kind === 'document' ? id.slice(0, id.lastIndexOf('-')) : id,
    title: id,
    url: `${official}/${kind}/${id}`,
  }
}
