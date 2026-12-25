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
