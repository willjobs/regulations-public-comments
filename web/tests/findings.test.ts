import { expect, test } from 'vitest'
import { summarizeFindings } from '../src/findings'
import { example } from '../src/fixture'
import { indexMessages } from '../src/selectors'

test('the example exposes repetition, comparative topic counts and the posted peak', () => {
  const dataset = example
  const index = indexMessages(dataset.messages)
  const input = { index, topics: dataset.topics, grouped: true, postedEvidence: true }
  const findings = summarizeFindings({ ...input, records: dataset.records })
  expect(findings.map(({ id }) => id)).toEqual(['repetition', 'topic-ranking', 'posted-peak'])
  expect(findings[0].text).toContain('30 of 37')
  expect(findings[0].action).toContain('16 submissions')
  expect(findings[1].text).toContain('18 of 37')
  expect(findings[1].text).toContain('3 of 10')
  expect(findings[2].evidence).toEqual({ kind: 'day', value: '2025-04-06' })
  expect(summarizeFindings({ ...input, records: [...dataset.records].reverse() })).toEqual(findings)
})

test('handles empty, metadata-only, and tied dates without inventing a single leader', () => {
  const records = Array.from({ length: 6 }, (_, i) => ({
    id: String(i),
    posted: i < 3 ? '2025-04-01' : '2025-04-02',
    attachmentLinks: [],
  }))
  const input = { index: new Map(), grouped: false, postedEvidence: true }
  expect(summarizeFindings({ ...input, records: [] })).toEqual([])
  const findings = summarizeFindings({ ...input, records })
  expect(findings.map(({ id }) => id)).toEqual(['missing-text', 'posted-peak'])
  expect(findings[1].text).toContain('2 dates tie')
  expect(findings[1].evidence.kind).toBe('dates')
  expect(summarizeFindings({ ...input, records, postedEvidence: false })).toHaveLength(1)
})

test('quotes a matching record when the full-group representative is filtered out', () => {
  const records = example.records.filter((record) => record.id !== 'SAMPLE-001')
  const findings = summarizeFindings({
    records,
    index: indexMessages(example.messages),
    grouped: true,
    postedEvidence: false,
  })
  expect(findings[0].text).toContain('29 of 36')
  expect(findings[0].action).toContain('15 submissions')
  expect(findings[0].evidence).toEqual({ kind: 'group', value: 'sample-group-1' })
  expect(findings[0].excerpt).toBeTruthy()
})

test('names the unassigned bucket when it leads by distinct messages', () => {
  const records = Array.from({ length: 12 }, (_, i) => ({
    id: String(i),
    text: `Comment ${i + 1}`,
    attachmentLinks: [],
  }))
  const group = {
    representative: '0',
    groupId: 'repeat',
    members: records.slice(0, 8).map(({ id }) => id),
    topic: 'water',
  }
  const findings = summarizeFindings({
    records,
    index: indexMessages([group]),
    topics: [{ id: 'water', keywords: ['Water rates'], color: '#235440' }],
    grouped: true,
    postedEvidence: false,
  })
  const topic = findings.find(({ id }) => id === 'topic-ranking')
  expect(topic?.text).toContain('8 of 12 submissions with text')
  expect(topic?.text).toContain('The largest share of distinct messages has no clear topic (4 of 5)')
})
