import { describe, expect, test } from 'vitest'
import { includesAttachmentText, type FullAnalysis } from '../src/contracts'
import { attachmentNote } from '../src/coverage'
import {
  excludedNote,
  fullCoverage,
  fullFindings,
  fullTopicLabels,
  share,
  unassignedLabel,
} from '../src/full'
import { readSelection, selectionParams } from '../src/navigation'
import { readSnapshot } from '../src/snapshot'
import { fullSnapshot } from './fixtures/full'
import legacy from './fixtures/snapshot.json'

type Loose = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

function changed(change: (full: Loose, dataset: Loose) => void) {
  const snapshot = fullSnapshot()
  change(snapshot.dataset.fullAnalysis, snapshot.dataset)
  return snapshot
}

describe('full analysis contract', () => {
  test('accepts exact totals and leaves older snapshots as they were', () => {
    expect(readSnapshot(fullSnapshot()).fullAnalysis?.comments).toBe(6452)
    expect(readSnapshot(structuredClone(legacy)).fullAnalysis).toBeUndefined()
  })

  test.each<[string, (full: Loose) => void]>([
    [
      'optional counts',
      (full) => (delete full.countedOnly, delete full.attachmentOnly, delete full.verified),
    ],
    ['no representative', (full) => delete full.groups[0].representative],
    ['no shown list', (full) => delete full.groups[0].shown],
    ['no groups or topics', (full) => Object.assign(full, { groups: [], topics: [] })],
    ['emoji at the limit', (full) => (full.topics[0].examples[0].text = '💧'.repeat(600))],
  ])('accepts %s', (_, change) => {
    expect(() => readSnapshot(changed(change))).not.toThrow()
  })

  test.each<[string, (full: Loose, dataset: Loose) => void]>([
    ['an unknown field', (full) => (full.extra = 1)],
    ['a fractional count', (full) => (full.analyzed = 10.5)],
    ['a total unlike the source total', (full) => (full.comments = 7000)],
    ['more analyzed than published', (full) => (full.analyzed = 6453)],
    ['more distinct than analyzed', (full) => (full.distinct = 6001)],
    ['more groups than repeats allow', (full) => (full.groupCount = 2601)],
    ['group counts above repeats', (full) => (full.groups[0].count = 5000)],
    ['topic counts above analyzed', (full) => (full.unassigned.submissions = 600)],
    ['attachment-only comments that were also compared', (full) => (full.attachmentOnly.submissions = 453)],
    ['more counted-only than unloaded', (full) => (full.countedOnly = 6450)],
    ['a bad group id', (full) => (full.groups[0].id = 'g 1')],
    ['a repeated group id', (full) => (full.groups[1].id = 'g1')],
    ['reversed dates', (full) => (full.groups[0].firstPosted = '2025-04-03')],
    ['a long representative', (full) => (full.groups[0].representative.text = 'a'.repeat(2001))],
    ['a long example', (full) => (full.topics[0].examples[0].text = 'a'.repeat(601))],
    ['a bad example id', (full) => (full.topics[0].examples[0].id = 'javascript:1')],
    ['shared wording with an id', (full) => (full.groups[1].representative.id = 'SYN-1')],
    ['a shown record that is not loaded', (full) => (full.groups[0].shown = ['SYN-NONE'])],
    ['too many topics', (full) => (full.topics = Array(13).fill(full.topics[1]))],
    ['another source', (full) => (full.source = 'Elsewhere')],
    ['a missing date', (full) => delete full.collected],
    ['a nested setting', (full) => (full.analysisSettings.extra = {})],
    ['a sample that is not random', (_, dataset) => delete dataset.provenance.sampling],
  ])('rejects %s', (_, change) => {
    expect(() => readSnapshot(changed(change))).toThrow(/Invalid Explorer snapshot/)
  })

  test('words findings from every comment, not the loaded ones', () => {
    const snapshot = readSnapshot(fullSnapshot())
    const full = snapshot.fullAnalysis as FullAnalysis
    const texts = fullFindings(full, snapshot.postedCounts).map((finding) => finding.text)
    expect(texts[0]).toBe('78% of comments closely match one of two texts.')
    expect(texts[1]).toContain('6,000 of 6,452 published comments')
    expect(texts[2]).toContain('4,500 of 6,000 comments')
    expect(fullCoverage(full, 3)).toBe('All 6,452 comments counted · 3 to read')
    expect(fullCoverage({ ...full, failed: 1 }, 3)).toBe('6,452 comments counted · 3 to read')
    expect(fullCoverage({ ...full, analyzed: full.comments }, 3)).toBe(
      'All 6,452 comments analyzed · 3 to read',
    )
    expect(unassignedLabel(full)).toBe('Not in the topics listed')
    expect(share(1, 6000)).toBe('<0.1%')
  })

  test('says which comments were not compared', () => {
    const full = readSnapshot(fullSnapshot()).fullAnalysis as FullAnalysis
    expect(excludedNote(full)).toBe(
      '300 comments are only an attachment and 152 comments have no inline text, so they are not compared.',
    )
    expect(excludedNote({ ...full, analyzed: 6451, attachmentOnly: { submissions: 1 } })).toBe(
      '1 comment is only an attachment, so it is not compared.',
    )
    expect(excludedNote({ ...full, analyzed: 6452, attachmentOnly: { submissions: 0 } })).toBe(
      'Every comment had inline text to compare.',
    )
  })

  test('accepts attachment numbers and words them', () => {
    const candidate = changed((full) => (full.attachmentText = { submissions: 40, files: 41, unreadable: 7 }))
    const snapshot = readSnapshot(candidate)
    const full = snapshot.fullAnalysis as FullAnalysis
    expect(includesAttachmentText(snapshot)).toBe(true)
    expect(attachmentNote(full)).toBe(
      'Includes text from 41 attachments; 7 could not be read, such as scanned images.',
    )
    expect(attachmentNote({ attachmentText: { submissions: 1, files: 1, unreadable: 0 } })).toBe(
      'Includes text from 1 attachment.',
    )
    expect(attachmentNote({})).toBe('Attachment contents are outside this analysis.')
    expect(excludedNote(full)).toBe(
      '300 comments are only an attachment that could not be read and 152 comments have no text, so they are not compared.',
    )
    expect(fullFindings(full)[0].method).toContain('submitted and attachment text')
    expect(() =>
      readSnapshot(changed((full) => (full.attachmentText = { submissions: 5, files: 4, unreadable: 0 }))),
    ).toThrow(/Invalid Explorer snapshot/)
  })

  test('names topics by their keywords and counts comments by default', () => {
    const dataset = readSnapshot(fullSnapshot())
    const full = dataset.fullAnalysis as FullAnalysis
    full.topics[1].keywords = full.topics[0].keywords
    expect([...fullTopicLabels(full).values()]).toEqual(['water access', 'water access (2)'])
    full.topics[0].name = 'Safe wells'
    full.topics[1].name = '“Every home needs safe water”'
    expect([...fullTopicLabels(full).values()]).toEqual(['Safe wells', '“Every home needs safe water”'])
    full.topics[1].submissions = full.topics[0].submissions + 1
    expect(fullFindings(full).find((finding) => finding.id === 'full-topic')?.text).toContain(
      'The largest topic, “Every home needs safe water”, has',
    )
    const state = readSelection(new URLSearchParams(), dataset)
    expect(state.distinct).toBe(false)
    expect(selectionParams('snapshot', state, true).has('distinct')).toBe(false)
    state.distinct = true
    const params = selectionParams('snapshot', state, true)
    expect(params.get('distinct')).toBe('1')
    expect(readSelection(params, dataset).distinct).toBe(true)
  })
})

test('individual comments lead with standout words, and a few dominant texts lead without them', () => {
  const full = readSnapshot(fullSnapshot()).fullAnalysis!
  const words = [
    { term: 'wells', query: 'well', count: 3999 },
    { term: 'creek', query: 'creek', count: 600 },
  ]
  const [dominant] = fullFindings({ ...full, words })
  expect(dominant.text).toBe('78% of comments closely match one of two texts.')
  expect(dominant.excerpt).toContain('drinking water')
  const varied = { ...full, analyzed: 4000, repeated: 40, groups: [{ ...full.groups[0], count: 20 }] }
  const [lead] = fullFindings({ ...varied, words })
  expect(lead.words).toEqual([
    { term: 'wells', query: 'well', share: 99 },
    { term: 'creek', query: 'creek', share: 15 },
  ])
  expect(lead.method).toBeUndefined()
  // Analyses published before words were added.
  const [plain] = fullFindings(varied)
  expect(plain.text).toBe('4,000 comments analyzed.')
  expect(plain.excerpt).toBeUndefined()
})

test('a snapshot accepts only standout words with possible counts', () => {
  const read = (words: unknown) => {
    const snapshot = fullSnapshot()
    Object.assign(snapshot.dataset.fullAnalysis, { words })
    return () => readSnapshot(snapshot)
  }
  const word = { term: 'wells', query: 'well', count: 5 }
  expect(read([word])().fullAnalysis!.words).toEqual([word])
  for (const invalid of [[{ ...word, count: 6001 }], [{ ...word, extra: 1 }], [word, word], 'wells'])
    expect(read(invalid)).toThrow()
})
