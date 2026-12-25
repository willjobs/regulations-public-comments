/**
 * Choose what to quote from a comment. Letters often open with a salutation, identifiers or a
 * restatement of the rule, so a quote starts at the first sentence of substance. Only the excerpt
 * is chosen this way: the comment itself is always shown in full.
 */
import { attachmentHeading, formatCommentText, withoutSignatureMark } from './comment-text'
import type { Dataset } from './contracts'
import { clip } from './selectors'

// Names that letters put in their headings, by the prefix of the document ID.
const agencies: Record<string, string> = {
  APHIS: 'animal plant health inspection service department agriculture usda',
  BLM: 'bureau land management department interior',
  CMS: 'centers medicare medicaid services department health human',
  DOT: 'department transportation',
  EPA: 'environmental protection agency',
  FDA: 'food drug administration department health human services',
  FWS: 'fish wildlife service department interior',
}
// Words that sentences about the act of commenting are made of.
const procedural = new Set(
  (
    'writing write submit submitting submitted submission comment comments letter proposed proposal rule ' +
    'rulemaking regulation regulations regarding re concerning docket number federal register agency ' +
    'public request petition determination status notice draft final amendment provide opportunity respond ' +
    'response behalf enclosed attached please'
  ).split(' '),
)
const stopWords = new Set(
  (
    'a about am an and are as at be been being by for from has have i in into is it its my of on or our ' +
    's that the their these this those to us was we were which with you your'
  ).split(' '),
)
const stance =
  /\b(?:oppose[sd]?|opposing|support(?:s|ed)?|urge[sd]?|against|reject|withdraw|should|must|not)\b/i

const salutation =
  /^(?:to whom(?:ever)? (?:it|this) may concern|dear [^,:.!?\n]{1,60}|(?:hello|hi|greetings|sirs?|madam)\b)\s*[,:.!-]*\s*/i
const heading =
  /^(?:re|ref|subject|attn|attention|docket|rin|date|from|to|via|submitted (?:by|via|to|electronically)|(?:public )?comments? (?:submitted|on|regarding|re|by|from|of|to)\b)/i
const opening = /^(?:thank you|my name is|sincerely|respectfully submitted)\b/i
const identifier =
  /\b[A-Z]{2,}(?:[-_][A-Z0-9]+)*[-_](?:19|20)\d\d[-_]\d{3,}\b|\bRIN\b|\b\d{4}-[A-Z]{2}\d{2}\b|\b(?:docket|agency) (?:no\b|number|id\b)/i
const abbreviation = /\b(?:Mr|Mrs|Ms|Dr|St|Mt|No|Co|Inc|vs|e\.g|i\.e|U\.S|[A-HJ-Z])\.$/
// A long letter whose first sentences are all boilerplate is quoted from its start.
const scanned = 40

const wordsOf = (text: string) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []

/** The titles and agency names that a quote should not merely repeat. */
export function excerptContext(dataset: Pick<Dataset, 'title' | 'source'>): string[] {
  const agency = dataset.source?.split('/').at(-1)?.split('-')[0] ?? ''
  return [dataset.title, agency, agencies[agency] ?? '']
}

function sentences(text: string) {
  const result: { start: number; value: string }[] = []
  const breaks = /\n+|(?<=[.!?]["'”’)]?)[ \t]+/g
  let start = 0
  for (let done = false; !done && result.length < scanned;) {
    const found = breaks.exec(text)
    done = !found
    const value = text.slice(start, found?.index ?? text.length)
    // "Dr. " does not end a sentence.
    if (found && !found[0].includes('\n') && abbreviation.test(value)) continue
    if (value.trim()) result.push({ start, value: value.trim() })
    if (found) start = found.index + found[0].length
  }
  return result
}

function substantive(sentence: string, context: Set<string>) {
  if (heading.test(sentence) || opening.test(sentence) || identifier.test(sentence)) return false
  const words = wordsOf(sentence)
  if (words.length < 4) return false
  // Titles, names and addresses are capitalised throughout and do not end as sentences do.
  const all = sentence.match(/[\p{L}]+/gu) ?? []
  const capitals = all.filter((word) => /^\p{Lu}/u.test(word)).length
  if (!/[.!?]["'”’)]?$/.test(sentence) && capitals > 0.6 * all.length) return false
  const content = words.filter((word) => !stopWords.has(word))
  const repeated = content.filter((word) => context.has(word) || procedural.has(word)).length
  return repeated < (stance.test(sentence) ? 0.8 : 0.6) * content.length
}

/** The words to quote from. A short note that a file is attached gives way to the file's text. */
function quotableText(text: string) {
  const heading = attachmentHeading.exec(text)
  if (heading) {
    const note = text.slice(0, heading.index)
    if (/attach|enclos/i.test(note) && wordsOf(note).length <= 25) text = text.slice(heading.index)
  }
  return withoutSignatureMark(formatCommentText(text)).trim()
}

/** The text from its first sentence of substance, on one line. */
export function fromSubstance(text: string, context: string[]) {
  const readable = quotableText(text)
  const known = new Set(context.flatMap(wordsOf))
  let chosen = readable
  for (const { start, value } of sentences(readable)) {
    const greeting = salutation.exec(value)?.[0].length ?? 0
    const rest = value.slice(greeting)
    if (substantive(rest, known)) {
      chosen = readable.slice(start + greeting)
      break
    }
  }
  return chosen.replace(/\s+/g, ' ').trim()
}

export function excerpt(text: string, context: string[], length = 140) {
  return clip(fromSubstance(text, context), length)
}

/** One sentence of substance, to illustrate a topic. */
export function exampleSentence(text: string, context: string[], length = 180) {
  const readable = quotableText(text)
  const known = new Set(context.flatMap(wordsOf))
  const all = sentences(readable).map(({ value }) => value.slice(salutation.exec(value)?.[0].length ?? 0))
  const chosen = all.find((value) => substantive(value, known)) ?? all[0] ?? ''
  return clip(chosen.replace(/\s+/g, ' '), length)
}

/**
 * Quoted excerpts for a list of rows. Rows that would read the same show where their texts differ,
 * or are numbered outside the quotation marks when they do not.
 */
export function distinctExcerpts(texts: (string | undefined)[], context: string[], length = 140) {
  const full = texts.map((text) => (text === undefined ? '' : fromSubstance(text, context)))
  const result = full.map((text) => clip(text, length))
  const alike = new Map<string, number[]>()
  result.forEach((value, i) => {
    if (value) alike.set(value, [...(alike.get(value) ?? []), i])
  })
  for (const rows of alike.values()) {
    if (rows.length < 2) continue
    const words = rows.map((i) => full[i].split(' '))
    rows.forEach((row, n) => {
      // The first word at which this text differs from the most similar other one.
      let shared = 0
      words.forEach((other, m) => {
        let at = 0
        while (m !== n && at < other.length && other[at] === words[n][at]) at++
        if (m !== n) shared = Math.max(shared, at)
      })
      if (shared >= words[n].length) return
      const head = clip(full[row], Math.round(length * 0.4)).replace(/…$/, '')
      const tail = words[n].slice(Math.max(0, shared - 3)).join(' ')
      result[row] = `${head} … ${clip(tail, Math.round(length * 0.6))}`
    })
  }
  const seen = new Map<string, number>()
  return result.map((value) => {
    const count = (seen.get(value) ?? 0) + 1
    seen.set(value, count)
    if (!value) return value
    return count > 1 ? `“${value}” (version ${count})` : `“${value}”`
  })
}
