import { expect, test } from 'vitest'
import { adapter } from '../src/adapter'
import { encodeExport, parseImport } from '../src/files'
import { readSelection, selectionParams } from '../src/navigation'
import { countUnits, indexMessages, matches, search } from '../src/selectors'

test('resolves approved source URLs and rejects arbitrary host, credentials, and route', () => {
  expect(adapter.resolve('https://www.regulations.gov/document/EPA-HQ-2024-0001-1234?q=1')).toMatchObject({
    docket: 'EPA-HQ-2024-0001',
    kind: 'document',
  })
  expect(adapter.resolve('https://www.regulations.gov/document/EPA-HQ-OAR-2024-0001-1234')).toMatchObject({
    docket: 'EPA-HQ-OAR-2024-0001',
    kind: 'document',
  })
  expect(adapter.resolve('FTC-2024-0001')).toMatchObject({ kind: 'docket' })
  expect(adapter.resolve('FDA-2009-N-0501')).toMatchObject({ kind: 'docket' })
  expect(adapter.resolve('https://www.regulations.gov/document/FDA-2009-N-0501-0012')).toMatchObject({
    kind: 'document',
    docket: 'FDA-2009-N-0501',
  })
  for (const url of [
    'https://www.regulations.gov.example/docket/EPA-HQ-2024-0001',
    'https://user@www.regulations.gov/docket/EPA-HQ-2024-0001',
    'https://www.regulations.gov/comment/EPA-HQ-2024-0001-1234',
  ]) {
    expect(() => adapter.resolve(url)).toThrow()
  }
})

test('imports package fields and multiline text, reports missing and duplicate records, and round trips both formats', () => {
  const dataset = parseImport(
    'sample.csv',
    'Comment ID,Comment On Document ID,Comment,Posted Date,Organization,Attachment Count\r\nEPA-HQ-2024-0001-0088,SAMPLE-PARENT,,2024-01-01,,0\r\nEPA-HQ-2024-0001-0088,,"Line one\r\nLine two",,Test Org,2\r\n,,missing,,,\r\n',
  )
  expect(dataset.description).toContain('1 missing IDs skipped · 1 duplicate rows merged')
  expect(dataset.records[0]).toMatchObject({
    text: 'Line one\r\nLine two',
    parent: 'SAMPLE-PARENT',
    organization: 'Test Org',
    attachmentCount: 2,
  })
  for (const format of ['csv', 'json'] as const) {
    expect(parseImport(`again.${format}`, encodeExport(dataset.records, format)).records).toEqual(
      dataset.records,
    )
  }
  expect(parseImport('empty.csv', 'commentId,comment\n').records).toEqual([])
  expect(() => parseImport('invalid.json', '[{"id":5}]')).toThrow()
  expect(() => parseImport('invalid.csv', 'title\nHello')).toThrow()
})

test('filters use fixture assignments and keep a group distinct even when its representative is out of scope', () => {
  const dataset = adapter.example()
  const index = indexMessages(dataset.messages)
  const selected = dataset.records.filter((record) =>
    matches(
      record,
      [
        { category: 'topic', value: 'notice', label: '' },
        { category: 'date', value: 'posted/2025-04-06/2025-04-06', label: '' },
      ],
      index,
    ),
  )
  expect(selected.map((record) => record.id)).toEqual(['SAMPLE-006', 'SAMPLE-012'])
  expect(countUnits(selected, index, true)).toBe(1)
  expect(countUnits(selected, index, false)).toBe(2)
  expect(search(dataset, selected, 'smart', 'bill assistance').map((record) => record.id)).toEqual([
    'SAMPLE-006',
  ])
  expect(search(dataset, selected, 'exact', 'budget worksheet').map((record) => record.id)).toEqual([
    'SAMPLE-006',
  ])
})

test('imports JSON:API attachment relationships and downloader attachment resources', () => {
  const url = 'https://downloads.regulations.gov/test/attachment_1.pdf'
  const attachment = {
    type: 'attachments',
    id: 'attachment-1',
    attributes: { fileFormats: [{ fileUrl: url }] },
  }
  const comment = {
    type: 'comments',
    id: 'comment-1',
    relationships: { attachments: { data: [{ type: 'attachments', id: attachment.id }] } },
  }
  const importJson = (value: object) => parseImport('attachments.json', JSON.stringify(value)).records[0]
  expect(importJson({ data: comment, included: [attachment] })).toMatchObject({
    attachmentCount: 1,
    attachmentLinks: [url],
  })
  expect(importJson(comment)).toMatchObject({ attachmentCount: 1, attachmentLinks: [] })
  expect(importJson([{ id: 'comment-1', attachments: [attachment] }])).toMatchObject({
    attachmentCount: 1,
    attachmentLinks: [url],
  })
  expect(importJson({ data: { ...comment, relationships: { attachments: { data: [] } } } })).toMatchObject({
    attachmentCount: 0,
    attachmentLinks: [],
  })
})

test('imports the checked-in Phase 1 dataset envelope and uses UTC for offset-aware dates', async () => {
  const { readFileSync } = await import('node:fs')
  const data = readFileSync('../examples/analytics/synthetic.json', 'utf8')
  const dataset = parseImport('phase-one.json', data)
  expect(dataset.records[0]).toMatchObject({
    id: 'SYN-00',
    docket: 'SYN-DOCKET',
    parent: 'SYN-DOC-1',
    parentObject: 'source-doc-1',
    posted: '2025-05-01',
    received: '2025-04-26',
    submitter: 'Rowan',
    attachmentCount: 0,
  })
  expect(dataset.records[0].source).toBeUndefined()
  expect(
    parseImport(
      'offset.json',
      '{"schema_version":"1.0","status":"partial","comments":[{"id":"local","posted_at":"2025-04-30T23:30:00-02:00"}]}',
    ),
  ).toMatchObject({
    partial: true,
    records: [{ posted: '2025-05-01' }],
  })
})

test('reimporting a partial explorer export preserves the coverage warning', () => {
  const records = [{ id: 'local-1', text: 'Inline evidence', withdrawn: true, attachmentLinks: [] }]
  const context = { index: new Map(), scope: 'selection', partial: true } as const
  for (const format of ['csv', 'json'] as const) {
    const data = encodeExport(records, format, context)
    expect(parseImport(`partial.${format}`, data)).toMatchObject({ partial: true, records })
  }
  expect(parseImport('native.csv', 'commentId,partial\nlocal-1,True\n').partial).toBe(true)
})

test('a topic map area restores from its link and intersects other filters', () => {
  const dataset = adapter.example()
  const index = indexMessages(dataset.messages)
  const params = new URLSearchParams({
    area: '0.12,0.18,0.35,0.48',
    date: 'posted/2025-04-06/2025-04-06',
    view: 'comments',
  })
  const selection = readSelection(params, dataset)
  const selected = dataset.records.filter((record) => matches(record, selection.filters, index))
  expect(selection.view).toBe('Comments')
  expect(selected.map((record) => record.id)).toEqual(['SAMPLE-006', 'SAMPLE-012'])
  expect(selectionParams(dataset.origin, selection).get('area')).toBe(params.get('area'))
  params.set('area', '0,NaN,1,1')
  expect(readSelection(params, dataset).filters.map((filter) => filter.category)).toEqual(['date'])
})

test('CSV and JSON round-trips retain attachment text provenance for the exported records', () => {
  const records = [
    {
      id: 'attachment',
      text: 'See attached.\n\nExtracted wording.',
      attachmentTextIncluded: true,
      attachmentLinks: [],
    },
    { id: 'inline', text: 'Inline only.', attachmentTextIncluded: false, attachmentLinks: [] },
  ]
  const context = {
    index: new Map(),
    scope: 'selection',
    partial: true,
    provenance: { attachmentTextRecords: 1 },
  } as const
  for (const format of ['csv', 'json'] as const) {
    const combined = parseImport(`combined.${format}`, encodeExport(records, format, context))
    expect(combined.records).toMatchObject(records)
    expect(combined.provenance?.attachmentTextRecords).toBe(1)
    expect(combined.description).toContain('attachment-derived text')

    const inline = parseImport(`subset.${format}`, encodeExport([records[1]], format, context))
    expect(inline.provenance?.attachmentTextRecords).toBeUndefined()
    expect(inline.provenance?.attachmentTextPossible).toBeUndefined()

    const legacy = parseImport(
      `earlier.${format}`,
      encodeExport([{ id: 'legacy', text: 'Text', attachmentLinks: [] }], format, context),
    )
    expect(legacy.provenance?.attachmentTextPossible).toBe(true)
  }
})
