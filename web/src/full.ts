import type { CommentRecord, FullAnalysis, PostedCounts } from './contracts'
import { postedNote } from './coverage'
import type { Finding } from './findings'
import { excerpt } from './excerpt'
import { percent } from './selectors'

/** Numbers over every comment. Never mix them with counts of the loaded records without a label. */

const number = (value: number) => value.toLocaleString('en-US')
/** A small share is not no share. */
export const share = (part: number, total: number) =>
  part && percent(part, total) < 0.1 ? '<0.1%' : `${percent(part, total)}%`
export const comments = (count: number) => `${number(count)} ${count === 1 ? 'comment' : 'comments'}`

const day = (value: string) =>
  new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(value + 'T00:00:00Z'))

export function dateRange(first?: string, last?: string) {
  const from = first ?? last
  if (!from) return 'Posted dates unavailable'
  const to = last ?? from
  return from === to ? `Posted ${day(from)}` : `Posted ${day(from)} to ${day(to)}`
}

/** The comments that the wording and topic numbers leave out, and why. */
export function excludedNote(full: FullAnalysis) {
  const attachments = full.attachmentOnly?.submissions ?? 0
  const blank = Math.max(0, full.comments - full.analyzed - attachments)
  const read = Boolean(full.attachmentText)
  const unread = read ? ' that could not be read' : ''
  const kind = read ? 'text' : 'inline text'
  const parts = [
    attachments && `${comments(attachments)} ${attachments === 1 ? 'is' : 'are'} only an attachment${unread}`,
    blank && `${comments(blank)} ${blank === 1 ? 'has' : 'have'} no ${kind}`,
  ].filter(Boolean)
  if (!parts.length) return `Every comment had ${kind} to compare.`
  return `${parts.join(' and ')}, so ${attachments + blank === 1 ? 'it is' : 'they are'} not compared.`
}

export function fullCoverage(full: FullAnalysis, readable: number) {
  // Files that could not be read are not counted, so "All" would overstate the coverage. Comments
  // that are only an attachment or have no text are counted but not analyzed.
  const covered = full.analyzed < full.comments ? 'counted' : 'analyzed'
  return `${full.failed ? '' : 'All '}${comments(full.comments)} ${covered} · ${number(readable)} to read`
}

export function fullCommentRecord(item: { id: string; text: string; posted?: string }): CommentRecord {
  return {
    id: item.id,
    text: item.text,
    posted: item.posted,
    source: `https://www.regulations.gov/comment/${item.id}`,
    attachmentLinks: [],
  }
}

/** Comments under no listed topic may belong to a smaller one, so say which it is. */
export function unassignedLabel(full: FullAnalysis) {
  const found = full.analysisSettings.topicsFound
  return typeof found === 'number' && found > full.topics.length
    ? 'Not in the topics listed'
    : 'No clear topic'
}

/** The builder chooses a few distinct terms for each topic, so all of them make its name. */
export function fullTopicLabels(full: FullAnalysis) {
  const labels = new Map<string, string>()
  const taken = new Set<string>()
  for (const topic of full.topics) {
    const name = topic.keywords.slice(0, 4).join(' · ')
    let label = name
    for (let next = 2; taken.has(label.toLowerCase()); next++) label = `${name} (${next})`
    taken.add(label.toLowerCase())
    labels.set(topic.id, label)
  }
  return labels
}

// The same rule as the library builder, so the home page and the analysis agree.
function wording(full: FullAnalysis, context: string[]): Finding {
  const largest = full.groups
    .slice(0, 3)
    .filter((group) => group.count >= 0.05 * full.analyzed)
    .map((group) => group.count)
  const matching = largest.reduce((sum, count) => sum + count, 0)
  const leading = full.analyzed >= 20 && matching >= 0.25 * full.analyzed
  const distinctive = full.analyzed - full.repeated
  const mostlyDistinctive = full.repeated > 0 && full.analyzed >= 20 && distinctive >= 0.75 * full.analyzed
  const first = full.groups[0]
  return {
    id: 'full-wording',
    family: 'wording',
    score: 100,
    text: leading
      ? `${number(matching)} of ${comments(full.analyzed)} closely match ${
          largest.length === 1 ? 'one text' : `one of ${largest.length} texts`
        }.`
      : mostlyDistinctive
        ? `${number(distinctive)} of ${comments(full.analyzed)} don't closely match any other.`
        : full.repeated
          ? `${number(full.repeated)} of ${comments(full.analyzed)} closely match at least one other comment.`
          : `${comments(full.analyzed)} were compared, with no closely matching wording found.`,
    method: `Compares the ${
      full.attachmentText ? 'submitted and attachment' : 'inline'
    } text of every comment. ${number(full.analyzed)} of ${comments(
      full.comments,
    )} were compared. ${excludedNote(full)}`,
    evidence: full.groups.length ? { kind: 'groups' } : { kind: 'records' },
    action: full.groups.length ? 'See the largest groups' : 'Read comments',
    // The largest group's wording would misrepresent a set of mostly individual comments.
    excerpt:
      first?.representative && !mostlyDistinctive
        ? excerpt(first.representative.text, context, 160)
        : undefined,
  }
}

export function fullFindings(
  full: FullAnalysis,
  postedCounts?: PostedCounts,
  context: string[] = [],
): Finding[] {
  const findings = [wording(full, context)]
  let peak: [string, number] | undefined
  let tied = false
  let total = 0
  for (const [date, count] of postedCounts ?? []) {
    total += count
    if (!peak || count > peak[1]) {
      peak = [date, count]
      tied = false
    } else if (count === peak[1]) tied = true
  }
  if (peak && !tied && total >= 5 && peak[1] >= 2)
    findings.push({
      id: 'posted-peak',
      family: 'activity',
      score: 60,
      text: `${day(peak[0])} was the busiest posted date, with ${number(peak[1])} of ${number(total)} published comments.`,
      method: `Counts every published comment on this document by posted date. ${postedNote}`,
      evidence: { kind: 'dates' },
      action: 'View daily activity',
    })
  const largest = [...full.topics].sort((a, b) => b.submissions - a.submissions)[0]
  if (largest?.submissions)
    findings.push({
      id: 'full-topic',
      family: 'topics',
      score: 50,
      text: `The largest topic, “${fullTopicLabels(full).get(largest.id)}”, has ${number(largest.submissions)} of ${comments(
        full.analyzed,
      )} with text (${percent(largest.submissions, full.analyzed)}%).`,
      method: 'Each comment has at most one primary topic and may discuss several issues.',
      evidence: { kind: 'topics' },
      action: 'Compare topic counts',
    })
  return findings
}
