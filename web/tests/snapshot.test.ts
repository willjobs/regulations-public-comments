import { describe, expect, test } from 'vitest'
import { readSnapshot } from '../src/snapshot'

import example from './fixtures/snapshot.json'

function fixture() {
  return structuredClone(example)
}

describe('public snapshot contract', () => {
  test('loads a schema 1 document with grouped, plotted original records', () => {
    const candidate = fixture()
    expect(readSnapshot(candidate)).toEqual(candidate.dataset)
  })

  test('accepts attachment text coverage in a featured snapshot', () => {
    const candidate = fixture()
    const record = candidate.dataset.records.find((row) => row.text)!
    Object.assign(record, { attachmentTextIncluded: true })
    record.text = 'See attached.\n\nThe attached comment discusses river restoration.'
    Object.assign(candidate.dataset.provenance, { attachmentTextRecords: 1 })
    const snapshot = readSnapshot(candidate)
    expect(snapshot.provenance?.attachmentTextRecords).toBe(1)
    expect(snapshot.records.find((row) => row.id === record.id)?.text).toBe(record.text)
    Object.assign(candidate.dataset.provenance, {
      attachmentTextRecords: candidate.dataset.records.length + 1,
    })
    expect(() => readSnapshot(candidate)).toThrow(/Invalid Explorer snapshot/)
  })

  test('opens published comments when there are no repeat groups or topic clusters', () => {
    const candidate = fixture()
    candidate.dataset.topics = []
    const source = candidate.dataset.messages[0]
    const individual = source.members.map((id) => ({
      representative: id,
      members: [id],
      point: source.point,
    }))
    const ungrouped = candidate.dataset.messages.slice(1).map(({ representative, members, point }) => ({
      representative,
      members,
      point,
    }))
    const dataset = { ...candidate.dataset, messages: [...individual, ...ungrouped] }
    expect(readSnapshot({ ...candidate, dataset })).toEqual(dataset)
  })

  test('rejects a dangling or multiply assigned member', () => {
    const dangling = fixture()
    dangling.dataset.messages[0].members.push('SYN-MISSING')
    const overlapping = fixture()
    overlapping.dataset.messages[0].members.push(overlapping.dataset.records[2].id)
    expect(() => readSnapshot(dangling)).toThrow(/Invalid Explorer snapshot/)
    expect(() => readSnapshot(overlapping)).toThrow(/Invalid Explorer snapshot/)
  })

  test('rejects an embedded external link or private attributes', () => {
    const candidate = fixture()
    candidate.dataset.records[0].source = 'https://example.invalid/comment'
    expect(() => readSnapshot(candidate)).toThrow(/Invalid Explorer snapshot/)
    const unexpected = fixture()
    Object.assign(unexpected.dataset.records[0], { metadata: {} })
    expect(() => readSnapshot(unexpected)).toThrow(/Invalid Explorer snapshot/)
    const privateProvenance = fixture()
    Object.assign(privateProvenance.dataset.provenance, { rawRows: [] })
    expect(() => readSnapshot(privateProvenance)).toThrow(/Invalid Explorer snapshot/)
  })

  test('rejects dates that would not match the timeline day filters', () => {
    const candidate = fixture()
    Object.assign(candidate.dataset.records[0], { posted: '2025-05-01T00:00:00Z' })
    expect(() => readSnapshot(candidate)).toThrow(/Invalid Explorer snapshot/)
    Object.assign(candidate.dataset.records[0], { posted: '2025-05-01' })
    expect(readSnapshot(candidate).records[0].posted).toBe('2025-05-01')
  })

  test('rejects an unknown snapshot version or missing projection', () => {
    const candidate = fixture()
    expect(() => readSnapshot({ ...candidate, schemaVersion: 2 })).toThrow(/Invalid Explorer snapshot/)
    candidate.dataset.messages.forEach((message) => delete (message as { point?: number[] }).point)
    expect(() => readSnapshot(candidate)).toThrow(/Invalid Explorer snapshot/)
  })
})
