import { formatCommentText, withoutSignatureMark } from './comment-text'
import type { CommentRecord } from './contracts'
import { clip } from './selectors'

export const maxVariationMembers = 500

export type Difference = { removed: string; added: string; count: number }

// A signature is short, so longer text is never one. This also bounds the work on public input.
const maxSignatureLength = 200
const closing =
  /^(?:[Ss]incerely|[Rr]egards|[Rr]espectfully|[Tt]hank [Yy]ou|[Tt]hanks|[Bb]est|[Yy]ours [Tt]ruly|[Ss]igned)(?!\p{L})/u
const capitalised = /^\p{Lu}[\p{L}.'’-]*$/u
const postcode = /^\d{5}(?:-\d{4})?$/

/** An optional closing followed by at most eight capitalised words, places or postcodes. */
function isSignature(text: string) {
  if (text.length > maxSignatureLength) return false
  let rest = text.replace(/^[\s,.~–—-]+/, '')
  const greeting = closing.exec(rest)
  // Only a closing may be followed by a colon or exclamation mark.
  if (greeting) rest = rest.slice(greeting[0].length).replace(/^[\s,.!:–—-]+/, '')
  const words = rest
    // A period may join a word ("J.Smith") but always separates a following postcode.
    .split(/[\s,]+|\.(?=\d{5})/)
    .map((word) => word.replace(/^\.+/, ''))
    .filter(Boolean)
  return (
    words.length <= 8 &&
    words.every((word) => capitalised.test(word) || postcode.test(word.replace(/\.+$/, '')))
  )
}

const boundary = (text: string, at: number) =>
  at === 0 || at === text.length || text[at - 1] === ' ' || text[at] === ' '

/** Trim the shared start and end, at word boundaries, in time linear in the text lengths. */
function difference(base: string, other: string) {
  const length = Math.min(base.length, other.length)
  let start = 0
  while (start < length && base[start] === other[start]) start++
  while (start > 0 && !(boundary(base, start) && boundary(other, start))) start--
  let end = 0
  while (end < length - start && base[base.length - 1 - end] === other[other.length - 1 - end]) end++
  while (end > 0 && !(boundary(base, base.length - end) && boundary(other, other.length - end))) end--
  return {
    removed: base.slice(start, base.length - end).trim(),
    added: other.slice(start, other.length - end).trim(),
    rest: base.slice(base.length - end).trim(),
  }
}

/** Describe how the submissions of one wording group differ from their most common wording. */
export function compareWording(members: CommentRecord[], representative?: string) {
  const readable = members.filter((record) => record.text)
  const compared = readable.slice(0, maxVariationMembers)
  const texts = compared.map((record) =>
    withoutSignatureMark(formatCommentText(record.text!)).replace(/\s+/g, ' ').trim(),
  )
  const counts = new Map<string, number>()
  for (const text of texts) counts.set(text, (counts.get(text) ?? 0) + 1)
  let base = texts[compared.findIndex((record) => record.id === representative)] ?? texts[0] ?? ''
  for (const [text, count] of counts) if (count > (counts.get(base) ?? 0)) base = text

  const differences = new Map<string, Difference>()
  for (const [text, count] of counts) {
    if (text === base) continue
    const { removed, added, rest } = difference(base, text)
    if (isSignature(removed) && isSignature(added) && isSignature(rest)) continue
    const key = JSON.stringify([removed, added])
    const known = differences.get(key)
    if (known) known.count += count
    else differences.set(key, { removed, added, count })
  }
  return {
    identical: counts.get(base) ?? 0,
    compared: compared.length,
    capped: readable.length > compared.length,
    differences: [...differences.values()]
      .sort((a, b) => b.count - a.count)
      .slice(0, 5)
      .map(({ removed, added, count }) => ({ removed: clip(removed, 160), added: clip(added, 160), count })),
  }
}
