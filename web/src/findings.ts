import type { CommentRecord, Message, PostedCounts, StandoutWord, Topic } from './contracts'
import { postedNote, type SampleKind } from './coverage'
import { excerpt } from './excerpt'
import { dominantTexts, percent, textCount, unassigned, wholePercent } from './selectors'
import { topicLabels } from './topic-labels'

type Evidence =
  | { kind: 'records' | 'groups' | 'topics' | 'attachments' | 'dates' }
  | { kind: 'group' | 'topic' | 'day'; value: string }

export type Finding = {
  id: string
  family: 'wording' | 'words' | 'activity' | 'topics' | 'coverage'
  score: number
  text: string
  method?: string
  evidence: Evidence
  action: string
  excerpt?: string
  /** Terms to show as links to the comments that use them. */
  words?: { term: string; query: string; share: number }[]
}

type Inputs = {
  records: CommentRecord[]
  index: Map<string, Message>
  topics?: Topic[]
  grouped: boolean
  /** Words that stand out. Pass only for a whole collection, which they were chosen from. */
  words?: StandoutWord[]
  postedEvidence: boolean
  reportedTotal?: number
  includesAttachmentText?: boolean
  sample?: SampleKind
  /** Published totals by day. Pass only for an unfiltered random sample. */
  postedCounts?: PostedCounts
  /** Titles and names that a quote should not merely repeat. */
  context?: string[]
}

const number = new Intl.NumberFormat('en-US')
const date = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  timeZone: 'UTC',
})
const plural = (count: number, noun: string) => `${number.format(count)} ${noun}${count === 1 ? '' : 's'}`

function increment(counts: Map<string, number>, key: string) {
  counts.set(key, (counts.get(key) ?? 0) + 1)
}

function leaders(counts: Map<string, number>) {
  let max = 0
  let keys: string[] = []
  for (const [key, count] of counts) {
    if (count > max) {
      max = count
      keys = [key]
    } else if (count === max) keys.push(key)
  }
  return { max, keys }
}

export function wordsFinding(words: StandoutWord[], total: number): Finding {
  return {
    id: 'words',
    family: 'words',
    score: 78,
    text: 'Words that stand out',
    evidence: { kind: 'records' },
    action: 'Read comments',
    words: words.map(({ term, query, count }) => ({ term, query, share: wholePercent(count, total) })),
  }
}

/** Summarize the exact analytical selection. Order and prose depend only on the input. */
export function summarizeFindings({
  records,
  index,
  topics,
  grouped,
  words,
  postedEvidence,
  reportedTotal,
  includesAttachmentText = false,
  sample = 'complete',
  postedCounts,
  context = [],
}: Inputs): Finding[] {
  const candidates: Finding[] = []
  // Counts from a sample must never read as counts of everything published.
  const sampled = sample === 'complete' ? '' : 'sampled '
  const submissions = `${sampled}submissions`
  const selected = sampled ? 'sampled' : 'selected'
  const textLabel = includesAttachmentText ? 'usable text' : 'inline text'
  const textSource = includesAttachmentText
    ? 'Text includes the submission and any attachment text the workflow could extract.'
    : 'Attachment contents are outside this analysis.'
  const days = new Map<string, number>()
  const groups = new Map<string, number>()
  const examples = new Map<string, CommentRecord>()
  const submissionsByTopic = new Map<string, number>()
  const messagesByTopic = new Map<string, number>()
  const seen = new Set<string>()
  let dated = 0
  let inline = 0
  let repeated = 0
  let attachments = 0
  let organizations = 0
  for (const record of records) {
    if (record.posted) {
      dated++
      increment(days, record.posted)
    }
    if ((record.attachmentCount ?? 0) > 0) attachments++
    if (record.organization?.trim()) organizations++
    if (!record.text) continue
    inline++
    const message = index.get(record.id)
    const group = grouped ? message?.groupId : undefined
    if (group) {
      repeated++
      increment(groups, group)
      const prior = examples.get(group)
      if (
        !prior ||
        record.id === message?.representative ||
        (prior.id !== message?.representative && record.id < prior.id)
      )
        examples.set(group, record)
    }
    if (topics?.length) {
      const topic = message?.topic ?? unassigned
      const messageId = message?.representative ?? record.id
      increment(submissionsByTopic, topic)
      if (!seen.has(messageId)) {
        seen.add(messageId)
        increment(messagesByTopic, topic)
      }
    }
  }

  const dominant = words && dominantTexts([...groups.values()], inline)
  if (words?.length && !dominant) candidates.push(wordsFinding(words, inline))

  if (dominant || (inline >= 10 && repeated / inline >= 0.5)) {
    const largest = leaders(groups)
    const group = largest.keys.length === 1 ? largest.keys[0] : undefined
    candidates.push({
      id: 'repetition',
      family: 'wording',
      score: 80 + repeated / inline,
      text: dominant
        ? `${wholePercent(dominant.matching, inline)}% of ${submissions} with ${textLabel} closely match ${textCount(dominant.texts)}.`
        : `${number.format(repeated)} of ${number.format(inline)} ${submissions} with ${textLabel} belong to repeated-wording groups.`,
      method: `Counts each selected submission with ${textLabel} once. Similar wording alone cannot establish coordination or intent.`,
      evidence: group ? { kind: 'group', value: group } : { kind: 'groups' },
      action: group
        ? `Read ${plural(largest.max, `${sampled}submission`)} in the largest group`
        : 'Browse wording groups',
      excerpt: group ? excerpt(examples.get(group)!.text!, context, 160) : undefined,
    })
  }

  if (grouped && !dominant && inline >= 10 && repeated >= 2 && repeated / inline < 0.5) {
    candidates.push({
      id: 'distinct-messages',
      family: 'wording',
      score: 49,
      text: `${number.format(inline)} ${selected} submissions with ${textLabel} represent ${plural(inline - repeated + groups.size, 'distinct message')}.`,
      method: `Counts each wording group once and each ungrouped submission with ${textLabel} once.`,
      evidence: { kind: 'groups' },
      action: 'Browse wording groups',
    })
  }

  // A random sample supports date claims only through the exact published totals, and an
  // older date-window sample supports none at all.
  const totals = sample === 'random-sample' && postedCounts ? new Map(postedCounts) : undefined
  const dateDays = totals ?? days
  const dateTotal = totals ? [...totals.values()].reduce((sum, count) => sum + count, 0) : dated
  const dateNoun = totals ? 'published comments' : 'dated submissions'
  const dateEvidence = postedEvidence && (sample === 'complete' || !!totals)

  const peak = leaders(dateDays)
  if (dateEvidence && dateTotal >= 5 && peak.max >= 2) {
    const day = peak.keys.length === 1 ? peak.keys[0] : undefined
    const label = day ? date.format(new Date(day + 'T00:00:00Z')) : undefined
    const loaded = day ? (days.get(day) ?? 0) : 0
    const openDay = !!day && (!totals || loaded > 0)
    candidates.push({
      id: 'posted-peak',
      family: 'activity',
      score: 45 + (30 * peak.max) / dateTotal,
      text: label
        ? `${label} was the busiest posted date, with ${number.format(peak.max)} of ${number.format(dateTotal)} ${dateNoun}.`
        : `${plural(peak.keys.length, 'date')} tie for the busiest posted day, with ${plural(peak.max, totals ? 'published comment' : 'submission')} each.`,
      method: totals
        ? `Counts every published comment on this document by posted date, including comments outside the sample. ${
            day && !loaded ? 'The sample has no comments posted that day. ' : ''
          }${postedNote}`
        : `Uses posted dates in the current selection. ${plural(records.length - dated, 'submission')} without a posted date excluded.`,
      evidence: openDay ? { kind: 'day', value: day } : { kind: 'dates' },
      action: openDay
        ? `View ${plural(totals ? loaded : peak.max, `${sampled}submission`)} posted that day`
        : 'View daily activity',
    })
  }

  if (dateEvidence && dateTotal >= 10 && dateDays.size > 3) {
    let best = 0
    for (const [day, count] of dateDays) {
      const start = Date.parse(day)
      const next = (offset: number) => new Date(start + offset * 86_400_000).toISOString().slice(0, 10)
      best = Math.max(best, count + (dateDays.get(next(1)) ?? 0) + (dateDays.get(next(2)) ?? 0))
    }
    if (best / dateTotal >= 0.65)
      candidates.push({
        id: 'date-concentration',
        family: 'activity',
        score: 65,
        text: `${number.format(best)} of ${number.format(dateTotal)} ${dateNoun} were posted within three consecutive days.`,
        method: totals
          ? `Compares three-day calendar windows using every published comment on this document. ${postedNote}`
          : 'Compares three-day calendar windows using the posted dates in this selection.',
        evidence: { kind: 'dates' },
        action: 'View posted activity',
      })
  }

  if (topics?.length && seen.size >= 5 && inline >= 10) {
    const byVolume = leaders(submissionsByTopic)
    const byMessage = leaders(messagesByTopic)
    const leading =
      byVolume.keys.length === 1 ? topics.find((topic) => topic.id === byVolume.keys[0]) : undefined
    if (leading && (byMessage.keys.length !== 1 || byMessage.keys[0] !== leading.id)) {
      const distinctLeader = topics.find(
        (topic) => byMessage.keys.length === 1 && topic.id === byMessage.keys[0],
      )
      const distinctCount = `${byMessage.max} of ${seen.size}`
      const distinctFinding =
        byMessage.keys.length > 1
          ? ` ${byMessage.keys.length} categories tie for first when counting distinct messages (${distinctCount} each).`
          : distinctLeader
            ? ` “${topicLabels(topics).get(distinctLeader.id)}” leads by distinct messages (${distinctCount}).`
            : ` The largest share of distinct messages has no clear topic (${distinctCount}).`
      candidates.push({
        id: 'topic-ranking',
        family: 'topics',
        score: 74,
        text:
          `“${topicLabels(topics).get(leading.id)}” leads by volume (${byVolume.max} of ${inline} ${submissions} with text).` +
          distinctFinding,
        method:
          'Uses existing topic assignments, with one primary topic per message. Both totals include text with no clear topic.',
        evidence: { kind: 'topics' },
        action: 'Compare topic counts',
      })
    } else if (leading && byVolume.max / inline >= 0.35) {
      candidates.push({
        id: 'leading-topic',
        family: 'topics',
        score: 54,
        text: `${percent(byVolume.max, inline)}% of ${submissions} with ${textLabel} have “${topicLabels(topics).get(leading.id)}” as their primary topic (${byVolume.max} of ${inline}).`,
        method: 'Uses the assigned primary topic. Includes text with no clear topic in the denominator.',
        evidence: { kind: 'topic', value: leading.id },
        action: `View ${plural(byVolume.max, `${sampled}submission`)} on this topic`,
      })
    }
  }

  const missing = records.length - inline
  if (missing && (missing >= 3 || !inline)) {
    candidates.push({
      id: 'missing-text',
      family: 'coverage',
      score: !inline ? 100 : 30,
      text:
        records.length === 1
          ? `The ${selected} submission has no ${textLabel}.`
          : `${number.format(missing)} of ${number.format(records.length)} ${selected} submissions have no ${textLabel}.`,
      method: `Wording and topic analysis use ${textLabel}. ${textSource}`,
      evidence: { kind: 'records' },
      action: 'Browse source submissions',
    })
  }
  if (attachments) {
    candidates.push({
      id: 'attachments',
      family: 'coverage',
      score: 25,
      text:
        records.length === 1
          ? `The ${selected} submission lists attachments.`
          : `${number.format(attachments)} of ${number.format(records.length)} ${selected} submissions list attachments.`,
      method: `Counts submissions with a positive attachment count. ${textSource}`,
      evidence: { kind: 'attachments' },
      action: `View ${plural(attachments, `${sampled}submission`)} with attachments`,
    })
  }

  if (
    reportedTotal !== undefined &&
    Number.isSafeInteger(reportedTotal) &&
    reportedTotal > records.length &&
    records.length
  ) {
    candidates.push({
      id: 'collection-coverage',
      family: 'coverage',
      score: 90,
      text: `This collection loaded ${number.format(records.length)} of ${number.format(reportedTotal)} API-reported public submissions.`,
      method:
        'Compares loaded records with the total reported by Regulations.gov for the collection request.',
      evidence: { kind: 'records' },
      action: 'Browse loaded submissions',
    })
  }
  if (organizations >= 3)
    candidates.push({
      id: 'organization-metadata',
      family: 'coverage',
      score: 20,
      text: `${number.format(organizations)} of ${number.format(records.length)} selected submissions include an organization name.`,
      method:
        'Counts submissions with a populated organization field. Several submissions may list the same name.',
      evidence: { kind: 'records' },
      action: 'Browse source submissions',
    })
  candidates.sort((a, b) => b.score - a.score || (a.id < b.id ? -1 : Number(a.id > b.id)))
  return candidates
    .filter((finding, i) => candidates.findIndex((other) => other.family === finding.family) === i)
    .slice(0, 3)
}
