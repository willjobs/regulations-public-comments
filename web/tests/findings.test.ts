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
