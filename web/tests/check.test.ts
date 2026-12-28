import { describe, expect, test } from 'vitest'
import {
  applyCheck,
  describeCheck,
  keepUnlisted,
  manyRemovals,
  modifiedLater,
  planCheck,
  type Header,
} from '../src/check'
import { readingOrder } from '../src/mirror'
import type { RawRow } from '../src/storage'

const id = (n: number) => `SYN-2025-0001-${String(n).padStart(4, '0')}`
const documentId = 'SYN-2025-0001-0100'

const header = (n: number, extra: Partial<Header> = {}): Header => ({
  id: id(n),
  modified: '2025-03-03T10:00:00Z',
  posted: '2025-03-03T05:00:00Z',
  withdrawn: false,
  relationships: { commentOnDocumentId: documentId },
  ...extra,
})

const row = (n: number, extra: Record<string, unknown> = {}): RawRow => ({
  commentId: id(n),
  modifyDate: '2025-03-03T10:00:00Z',
  postedDate: '2025-03-03T05:00:00Z',
  commentOnDocumentId: documentId,
  comment: `Text ${n}`,
  ...extra,
})

const listed = (headers: Header[]) => new Map(headers.map((entry) => [entry.id, entry]))

const saved = (...rows: RawRow[]) => new Map(rows.map((entry) => [entry.commentId, entry]))

describe('comparing a collection with the official listing', () => {
  test('compares modification times as instants', () => {
    expect(modifiedLater(header(1), row(1))).toBe(false)
    expect(modifiedLater(header(1, { modified: '2025-03-03T05:00:00-05:00' }), row(1))).toBe(false)
    expect(modifiedLater(header(1, { modified: '2025-03-03T10:00:01Z' }), row(1))).toBe(true)
    // A copy archived after the listed change already has it.
    expect(modifiedLater(header(1, { modified: '2025-03-02T10:00:00Z' }), row(1))).toBe(false)
    expect(modifiedLater(header(1, { modified: null }), row(1))).toBe(false)
    expect(modifiedLater(header(1), row(1, { modifyDate: undefined }))).toBe(true)
  })

  test('finds new, changed, withdrawn and unlisted comments', async () => {
    const plan = await planCheck(
      listed([
        header(1),
        header(2, { modified: '2025-04-01T00:00:00Z' }),
        header(3, { withdrawn: true }),
        header(5),
        header(6, { withdrawn: true }),
      ]),
      saved(row(1), row(2), row(3), row(4), row(7, { commentOnDocumentId: 'SYN-2025-0001-0999' })),
      { since: '', stretch: undefined },
    )
    expect(plan.missing.map((entry) => entry.id)).toEqual([id(5)])
    expect(plan.changed.map((entry) => entry.id)).toEqual([id(2)])
    expect(plan.withdrawn).toEqual([id(3)])
    expect(plan.removed).toEqual([id(4)])
    // Nothing was listed for its document, so nothing says that it is gone.
    expect(plan.unchecked).toBe(1)
  })

  test('removes nothing from a document for which the API listed nothing', async () => {
    const other = 'SYN-2025-0001-0101'
    const rows = saved(row(1), row(2), row(3, { commentOnDocumentId: other }))
    const options = { since: '', stretch: undefined }
    // One of two documents answers with an empty list.
    const one = await planCheck(listed([header(1)]), rows, options)
    expect(one).toMatchObject({ removed: [id(2)], unchecked: 1 })
    // Every document does.
    const all = await planCheck(listed([]), rows, options)
    expect(all).toMatchObject({ removed: [], unchecked: 3 })
  })

  test('counts many removals and can keep the unlisted comments', async () => {
    expect([manyRemovals(5, 10), manyRemovals(6, 10)]).toEqual([false, true])
    expect([manyRemovals(20, 1000), manyRemovals(21, 1000)]).toEqual([false, true])
    const plan = {
      missing: [],
      changed: [],
      removed: [id(1), id(2)],
      withdrawn: [id(3)],
      unchecked: 1,
    }
    expect(keepUnlisted(plan)).toMatchObject({ removed: [], withdrawn: [id(3)], unchecked: 3 })
  })

  test('says when a check covers only some of the collection', () => {
    const check = { on: '2025-05-01', added: 1, updated: 0, removed: 0, withdrawn: 0, unchecked: 0 }
    expect(describeCheck(check)).toBe(
      'Checked against Regulations.gov on May 1, 2025: 1 comment added, 0 updated.',
    )
    expect(describeCheck({ ...check, beforeMore: true })).toBe(
      'Some comments were checked against Regulations.gov on May 1, 2025, before more were loaded.',
    )
  })

  test('adds to a partial sample only inside the part already read', async () => {
    const order = await readingOrder(Array.from({ length: 30 }, (_, n) => id(n + 1)))
    const stretch = order[9].digest
    const rows = order.slice(0, 8).map((entry) => row(1, { commentId: entry.id, comment: entry.id }))
    const headers = order.map((entry) => header(1, { id: entry.id }))
    const plan = await planCheck(listed(headers), saved(...rows), { since: '', stretch })
    expect(plan.missing.map((entry) => entry.id).sort()).toEqual([order[8].id, order[9].id].sort())
    expect(plan.removed).toEqual([])
  })

  test('adds only comments posted on or after the chosen date', async () => {
    const plan = await planCheck(
      listed([header(1, { posted: '2025-01-01T05:00:00Z' }), header(2), header(3, { posted: null })]),
      saved(),
      { since: '2025-03-01', stretch: undefined },
    )
    expect(plan.missing.map((entry) => entry.id)).toEqual([id(2)])
  })

  test('merges fetched details in sample order and keeps what could not be fetched', async () => {
    const rows = saved(row(1), row(2), row(3), row(4), row(8))
    const plan = {
      missing: [header(5), header(6)],
      changed: [header(2), header(3), header(8)],
      removed: [id(4)],
      withdrawn: [id(1)],
      unchecked: 1,
    }
    const result = await applyCheck(
      plan,
      rows,
      new Map<string, RawRow | null>([
        [id(2), row(2, { comment: 'Edited' })],
        [id(3), row(3, { withdrawn: true })],
        [id(5), row(5)],
        [id(6), null],
        [id(8), null],
      ]),
      '',
      '2025-05-01',
    )
    expect(result.check).toEqual({
      on: '2025-05-01',
      added: 1,
      updated: 1,
      removed: 1,
      withdrawn: 2,
      unchecked: 3,
    })
    const expected = (await readingOrder([id(2), id(5), id(8)])).map((entry) => entry.id)
    expect(result.rows.map((entry) => entry.commentId)).toEqual(expected)
    expect(result.rows.find((entry) => entry.commentId === id(2))?.comment).toBe('Edited')
    // The input is left as it was.
    expect(rows.size).toBe(5)
  })
})
