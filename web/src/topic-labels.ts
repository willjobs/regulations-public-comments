import type { Topic } from './contracts'

const filler = new Set(['just', 'like', 'really', 'make', 'need', 'want'])
const cache = new WeakMap<Topic[], Map<string, string>>()

// Enough to fold the plurals that keyword lists repeat, such as "lands" and "utilities".
const singular = (word: string) =>
  word.length > 3 && word.endsWith('ies')
    ? `${word.slice(0, -3)}y`
    : word.length > 3 && word.endsWith('s') && !word.endsWith('ss')
      ? word.slice(0, -1)
      : word

type Term = { keyword: string; position: number; words: string[]; stems: string[] }

function terms(topic: Topic): Term[] {
  return topic.keywords.flatMap((keyword, position) => {
    const words = keyword.toLowerCase().split(/\s+/).filter(Boolean)
    return words.some((word) => filler.has(word))
      ? []
      : [{ keyword, position, words, stems: words.map(singular) }]
  })
}

/** Number a name that another topic already has. */
export function distinctLabel(name: string, taken: Set<string>) {
  let label = name
  for (let next = 2; taken.has(label.toLowerCase()); next++) label = `${name} (${next})`
  taken.add(label.toLowerCase())
  return label
}

/** Put a label in quotation marks, unless it is a quoted sentence already. */
export const quotedLabel = (label = '') => (label.startsWith('“') ? label : `“${label}”`)

function build(topics: Topic[]) {
  const lists = topics.map(terms)
  const shared = new Map<string, number>()
  for (const list of lists)
    for (const stem of new Set(list.flatMap((term) => term.stems)))
      shared.set(stem, (shared.get(stem) ?? 0) + 1)
  const sharing = (term: Term) => Math.min(...term.stems.map((stem) => shared.get(stem)!))

  const labels = new Map<string, string>()
  const taken = new Set<string>()
  topics.forEach((topic, i) => {
    if (topic.name) {
      labels.set(topic.id, distinctLabel(topic.name, taken))
      return
    }
    const chosen: Term[] = []
    const used = new Set<string>()
    const add = (term: Term) => {
      if (term.stems.some((stem) => used.has(stem))) return
      chosen.push(term)
      for (const stem of term.stems) used.add(stem)
    }
    // Words found in no other topic first, then the least shared ones until there are two.
    for (const term of lists[i]) if (chosen.length < 4 && sharing(term) === 1) add(term)
    for (const term of [...lists[i]].sort((a, b) => sharing(a) - sharing(b) || a.position - b.position))
      if (chosen.length < 2) add(term)

    const words = chosen.sort((a, b) => a.position - b.position).map((term) => term.keyword)
    if (!words.length) words.push(...topic.keywords.slice(0, 2))
    const join = () => words.join(' · ')
    for (const keyword of topic.keywords) {
      if (!taken.has(join().toLowerCase())) break
      if (!words.includes(keyword) && words.length < 4) words.push(keyword)
    }
    labels.set(topic.id, distinctLabel(join(), taken))
  })
  return labels
}

/** Display names for topics, unique within the set. Older analyses have only keywords to build one from. */
export function topicLabels(topics: Topic[]) {
  let labels = cache.get(topics)
  if (!labels) cache.set(topics, (labels = build(topics)))
  return labels
}
