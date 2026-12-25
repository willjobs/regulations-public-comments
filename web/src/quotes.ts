import { formatCommentText } from './comment-text'
import type { CommentRecord, Message, Topic } from './contracts'
import { unassigned } from './selectors'

export type Quote = { id: string; text: string }

const maxMessages = 2000
const maxCharacters = 5000
const maxQuotes = 30

const experience =
  /\b(?:my family\b|I(?:'ve| have| had)?(?: been)? (?:live[ds]?|living|work(?:ed|ing)?|hunt(?:ed|ing)?|ranch(?:ed|ing)?|farm(?:ed|ing)?|fish(?:ed|ing)?|grew up)\b|as an? (?:(?:lifelong|retired|former|[a-z]+[- ]generation) )?(?:rancher|hunter|teacher|farmer|nurse|veteran|student|parent|angler|fisherman|scientist|biologist|doctor|physician|landowner|resident|mother|father|grandparent|grandmother|grandfather|outfitter|grower|beekeeper|gardener)\b)/i

const excluded = [
  // Links, addresses and phone numbers.
  /https?:|www\.|\b[\w-]+\.(?:com|org|net|gov|edu)\b|\S@\S/i,
  /(?:\(\d{3}\)|\b\d{3})[\s.-]?\d{3}[\s.-]?\d{4}\b/,
  // Salutations, signatures and introductions.
  /^["'“‘]?(?:dear|hello|hi|greetings|to whom|good (?:morning|afternoon|evening)|sir|madam|sincerely|regards|respectfully|thank you|thanks|best|yours)\b/i,
  /\bmy name is\b/i,
  // Citations.
  /\b\d+\s*(?:U\.?\s?S\.?\s?C|C\.?\s?F\.?\s?R|FR)\b|§|\bsection \d|\bet al\b|\(\d{4}\)/i,
  // Sentences about the act of commenting.
  /\bI(?:'m| am) (?:writing|submitting|commenting)\b|\bI (?:write|submit)\b|\bdocket\b|\bpublic comment\b/i,
  // Profanity.
  /\b(?:damn(?:ed)?|hell|crap|shit\w*|bullshit|fuck\w*|bitch\w*|bastards?|asshole\w*|piss\w*)\b/i,
  // Remnants of HTML or character references.
  /<|>|&#?\w+;|\b(?:nbsp|href)\b/i,
]

const abbreviation = /\b(?:Mr|Mrs|Ms|Dr|St|Mt|Sen|Rep|Gov|No|Co|Inc|vs|e\.g|i\.e|U\.S|[A-HJ-Z])\.$/

// Quotes are promoted automatically, so leave out sentences that say where someone lives or how old
// they are. A state or region on its own is kept.
const states =
  'Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming'
const codes =
  'AL|AK|AZ|AR|CA|CO|CT|DC|D\\.C\\.|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY'
const placeName = /(?<![\p{L}])(?:\p{Lu}[\p{L}'.-]* ){0,3}\p{Lu}[\p{L}'.-]*$/u
const stateOnly = new RegExp(`^(?:${states})$`)

/** Whether a capitalised place is followed by its state, as opposed to a list of states. */
function namesTown(sentence: string) {
  for (const match of sentence.matchAll(new RegExp(`, (?:${states})(?!\\p{L})`, 'gu'))) {
    const place = placeName
      .exec(sentence.slice(0, match.index))?.[0]
      .replace(/^(?:(?:In|And|But|So|From|Across|Throughout|Both|Like|Near|Yet|For) )+/, '')
    // "New York, New York" is a town although its name is also a state.
    if (place && (!stateOnly.test(place) || match[0] === `, ${place}`)) return true
  }
  return false
}

const units = 'one|two|three|four|five|six|seven|eight|nine'
const tens = 'twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety'
const number = `(?:\\d{1,3}|(?:${tens})(?:[- ](?:${units}))?|${units}|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen)`
const adultNumber = `(?:\\d{2,3}|(?:${tens})(?:[- ](?:${units}))?)`
const measure = '(?!\\d|%|[.,]\\d| ?(?:percent|miles?|minutes?|hours?|feet|foot|acres?|yards?)\\b)'

const personal = [
  // "Moab, UT", a state with a ZIP code, street addresses and post office boxes.
  new RegExp(`\\p{Ll}\\.?, (?:${codes})(?!\\p{L})`, 'u'),
  new RegExp(`\\b(?:${codes}|${states}) \\d{5}\\b`),
  /\b\d{1,6} (?:(?:[NSEW]\.?|North|South|East|West) )?(?:(?:\p{Lu}[\p{L}'.-]*|\d+(?:st|nd|rd|th)) ){1,4}(?:Street|St|Avenue|Ave|Road|Rd|Drive|Dr|Lane|Ln|Court|Ct|Boulevard|Blvd|Way|Circle|Place|Trail|Terrace)(?![\p{L}])/u,
  /\b\d{1,6} (?:[NSEW]\.? )?(?:County Road|CR|Highway|Hwy|State Route|Route) \d+/,
  /\bP\.? ?O\.? Box \d/i,
  // Stated ages.
  new RegExp(`\\b${number}[- ](?:years?|yrs?)[- ](?:old|young|of age)\\b`, 'i'),
  new RegExp(`\\ball (?:of )?my ${number} years\\b`, 'i'),
  new RegExp(`\\bmy ${number} years (?:on (?:this )?(?:earth|the planet)|of life)\\b`, 'i'),
  new RegExp(
    `\\b(?:I am|I'm|I turned|I just turned)(?: now| almost| nearly)? ${adultNumber}\\b${measure}`,
    'i',
  ),
  new RegExp(`\\b(?:at age|aged|age of|at the age of) ${number}\\b`, 'i'),
  /\bin my (?:late |early |mid[- ])?(?:\d0'?s|twenties|thirties|forties|fifties|sixties|seventies|eighties|nineties)\b/i,
]

function sentences(text: string) {
  const result: string[] = []
  for (const line of text.split(/\n+/)) {
    let pending = ''
    for (const piece of line.split(/(?<=[.!?]["'”’)]?)\s+/)) {
      pending = pending ? `${pending} ${piece}` : piece
      if (abbreviation.test(pending)) continue
      result.push(pending.trim())
      pending = ''
    }
    if (pending) result.push(pending.trim())
  }
  return result
}

export function quotable(sentence: string) {
  if (sentence.length < 60 || sentence.length > 200) return false
  // Only whole sentences: a capital to start and closing punctuation to end.
  if (!/^["'“‘]?\p{Lu}/u.test(sentence) || !/[.!?]["'”’)]?$/.test(sentence)) return false
  const plain = sentence.replaceAll('’', "'")
  if (!experience.test(plain) || excluded.some((pattern) => pattern.test(plain))) return false
  if (namesTown(plain) || personal.some((pattern) => pattern.test(plain))) return false
  const letters = sentence.match(/\p{L}/gu)?.length ?? 0
  return (sentence.match(/\p{Lu}/gu)?.length ?? 0) <= letters / 2
}

const words = (text: string) => new Set(text.toLowerCase().match(/\p{L}+/gu))

function nearDuplicate(a: Set<string>, b: Set<string>) {
  let shared = 0
  for (const word of a) if (b.has(word)) shared++
  return shared >= 0.7 * (a.size + b.size - shared)
}

/**
 * Pick sentences about personal experience from comments outside repeated-wording groups,
 * taking one topic at a time. The result depends only on the input.
 */
export function selectQuotes(records: CommentRecord[], messages: Message[], topics: Topic[]): Quote[] {
  const byId = new Map(records.map((record) => [record.id, record]))
  const exampleRank = new Map(
    topics.flatMap((topic) => (topic.examples ?? []).map((id, rank) => [id, rank] as const)),
  )
  const buckets = new Map<string, { quote: Quote; rank: number }[]>(
    [...topics.map((topic) => topic.id), unassigned].map((id) => [id, []]),
  )
  let scanned = 0
  for (const message of messages) {
    if (message.groupId) continue
    const record = byId.get(message.representative)
    if (!record?.text || record.attachmentTextIncluded || record.withdrawn) continue
    if (++scanned > maxMessages) break
    const text = sentences(formatCommentText(record.text.slice(0, maxCharacters))).find(quotable)
    if (text)
      buckets
        .get(message.topic ?? unassigned)
        ?.push({ quote: { id: record.id, text }, rank: exampleRank.get(record.id) ?? Infinity })
  }
  const queues = [...buckets.values()].map((bucket) =>
    bucket.sort((a, b) => (a.rank === b.rank ? 0 : a.rank - b.rank)),
  )
  const chosen: Quote[] = []
  const seen: Set<string>[] = []
  const next = queues.map(() => 0)
  let added = true
  while (added && chosen.length < maxQuotes) {
    added = false
    for (let i = 0; i < queues.length && chosen.length < maxQuotes; i++) {
      while (next[i] < queues[i].length) {
        const { quote } = queues[i][next[i]++]
        const set = words(quote.text)
        if (seen.some((other) => nearDuplicate(set, other))) continue
        chosen.push(quote)
        seen.push(set)
        added = true
        break
      }
    }
  }
  return chosen
}
