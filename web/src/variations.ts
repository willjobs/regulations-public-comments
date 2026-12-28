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
// At the end of a text, where names are signed, any letter case counts.
const endClosing = new RegExp(closing.source, 'iu')
const stateNames = new RegExp(
  `(?<!\\p{L})(?:${[
    'alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|district of columbia',
    'florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland',
    'massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire',
    'new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania',
    'puerto rico|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia',
    'washington|west virginia|wisconsin|wyoming',
  ].join('|')})$`,
  'iu',
)
const abbreviations = new Set(
  (
    'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY ' +
    'NC ND OH OK OR PA PR RI SC SD TN TX UT VT VA WA WV WI WY'
  ).split(' '),
)
// Periods after initials and short titles do not end a sentence.
const abbreviated = /^(?:\p{L}|(?:\p{L}\.)+\p{L}|jr|sr|dr|mr|mrs|ms|st|mt|ft|apt|rev|phd)\.$/iu
const honorific = /^(?:mr|mrs|ms|miss|mx)(?![\p{L}])/iu
// A name can also be given in the body, right before the difference or inside it.
const introduction = /(?<!\p{L})my name(?: is|['’]s)(?!\p{L})/iu
const introduced = /(?<!\p{L})(?:my name(?: is|['’]s)|(?:sincerely|regards|signed),?)\s*$/iu
const selfNamed = /(?<!\p{L})I(?: am|['’]m),? \p{Lu}[\p{L}.'’-]* \p{Lu}\p{L}/u
// A street address, a state with a postcode, a phone number or an email address.
const contact = [
  /(?<!\S)\d{1,6}[a-z]? (?:[\p{L}\d.'’-]+ ){1,4}(?:street|st|avenue|ave|road|rd|drive|dr|lane|ln|court|ct|way|boulevard|blvd|place|pl|circle|cir|terrace|trail|highway|hwy|parkway|pkwy)(?![\p{L}\d])/iu,
  /(?<!\p{L})p\.? ?o\.? box \d/iu,
  /(?<!\p{L})\p{L}{2,}[.,]* \d{5}(?:-\d{4})?(?![\d,]|\.\d| \p{Ll})/u,
  /(?<!\d)\(?\d{3}\)?[ .-]{1,2}\d{3}[ .-]\d{4}(?!\d)/,
  /\S@\S+\.\p{L}/u,
]
// Words after a signature, which would otherwise make it look like part of the comment.
const afterword =
  /[\s,.–—-]*(?<!\p{L})(?:thank you(?: very much| for your time)?|thanks|sent from my [\p{L}\d ]{1,20})[\s.!]*$/iu
const endsSentence = (word: string) => /[.!?;:]$/.test(word) && !abbreviated.test(word)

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

/** A short ending that names a state or postcode, or has no sentence punctuation, in any letter case. */
function isEnding(text: string) {
  if (text.length > maxSignatureLength) return false
  if (isSignature(text)) return true
  let rest = text.replace(/^[\s,.~–—-]+/, '')
  const greeting = endClosing.exec(rest)
  if (greeting) rest = rest.slice(greeting[0].length).replace(/^[\s,.!:–—-]+/, '')
  const words = rest.split(/\s+/).filter(Boolean)
  // A title such as "Mrs." starts a name, which a street address can make long.
  if (honorific.test(rest) && words.length <= 16 && !words.some(endsSentence)) return true
  if (words.length > 8) return false
  const place = rest.replace(/[\s.]+$/, '')
  if (postcode.test(place.split(/[\s,]+/).at(-1)!) || stateNames.test(place)) return true
  // A two-letter state must look like one, since "me", "in" and "or" also end sentences.
  const [, comma, code = ''] = /(,?)\s*(?<!\p{L})(\p{L}{2})$/u.exec(place) ?? []
  if (abbreviations.has(code.toUpperCase()) && (comma || code === code.toUpperCase())) return true
  return !words.some(endsSentence)
}

/** Cut a name or place that follows the last sentence of a text. */
function withoutEnding(text: string) {
  // Only the last words can be a signature, which keeps this linear.
  const words = text.slice(Math.max(0, text.length - maxSignatureLength)).split(' ')
  let last = words.length - 1
  while (last >= 0 && !endsSentence(words[last])) last--
  const tail = words.slice(last + 1).join(' ')
  if (last < 0 || !tail || !isEnding(tail)) return text
  return text.slice(0, text.length - tail.length).trim()
}

const bare = (word: string) => word.replace(/[.,!?;:]+$/, '')
const join = (first: string, second: string) => `${first} ${second}`.trim()

/** Drop words both sides start with, such as a last word that only lost its period. */
function unshared(removed: string, added: string): [string, string] {
  const [a, b] = [removed.split(' '), added.split(' ')]
  let shared = 0
  while (shared < a.length && shared < b.length && bare(a[shared]) === bare(b[shared])) shared++
  const rest: [string, string] = [a.slice(shared).join(' '), b.slice(shared).join(' ')]
  return rest[0] || rest[1] ? rest : [removed, added]
}

const identifies = (text: string) =>
  introduction.test(text) || selfNamed.test(text) || contact.some((pattern) => pattern.test(text))

/** Whether both sides, with the word that follows them, read as a name such as "Jane Doe". */
function isName(removed: string, added: string, rest: string) {
  const next = rest.split(' ', 1)[0]
  const named = (side: string) => {
    if (!side) return true
    if (!isSignature(side)) return false
    const words = side.split(' ')
    return words.length > 1 || (!endsSentence(side) && capitalised.test(next))
  }
  return named(removed) && named(added)
}

/** Cut a short closing line, looking only at the last words. */
function withoutAfterword(text: string) {
  const at = Math.max(0, text.length - 60)
  return text.slice(0, at) + text.slice(at).replace(afterword, '')
}

/** The difference to show, or undefined when it may identify someone or is only a closing. */
function visible(base: string, other: string) {
  const shown = withoutNames(withoutAfterword(base), withoutAfterword(other))
  return shown && (identifies(shown.removed) || identifies(shown.added)) ? undefined : shown
}

function withoutNames(base: string, other: string) {
  if (base === other) return
  const { removed, added, rest, lead } = difference(base, other)
  if (introduced.test(lead) || isName(removed, added, rest)) return
  if (isSignature(removed) && isSignature(added) && isSignature(rest)) return
  // A shared surname, town or state after the difference is still part of the signature.
  if (!rest || isSignature(rest) || (rest.split(' ').length <= 2 && isEnding(rest))) {
    const [before, after] = unshared(removed, added)
    if (isEnding(join(before, rest)) && isEnding(join(after, rest))) return
  }
  if (rest) return { removed, added }
  // An edit can run on into the signature, so cut the signature from what is shown.
  const [before, after] = [withoutEnding(removed), withoutEnding(added)]
  if (honorific.test(before) || honorific.test(after)) return
  return before === after ? undefined : { removed: before, added: after }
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
    lead: base.slice(Math.max(0, start - 24), start),
  }
}

/** Describe how the comments of one wording group differ from their most common wording. */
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
  let hidden = 0
  for (const [text, count] of counts) {
    if (text === base) continue
    const shown = visible(base, text)
    if (!shown) {
      hidden += count
      continue
    }
    const { removed, added } = shown
    const key = JSON.stringify([removed, added])
    const known = differences.get(key)
    if (known) known.count += count
    else differences.set(key, { removed, added, count })
  }
  return {
    identical: counts.get(base) ?? 0,
    compared: compared.length,
    capped: readable.length > compared.length,
    /** Comments whose difference is left out because it may identify someone or is only a closing. */
    hidden,
    differences: [...differences.values()]
      .sort((a, b) => b.count - a.count)
      .slice(0, 5)
      .map(({ removed, added, count }) => ({ removed: clip(removed, 160), added: clip(added, 160), count })),
  }
}
