import { cleanup, fireEvent, render, screen } from '@testing-library/svelte'
import { afterEach, expect, test, vi } from 'vitest'
import Record from '../src/Record.svelte'
import Timeline from '../src/Timeline.svelte'
import { example } from '../src/fixture'
import { indexMessages, type Filter } from '../src/selectors'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('renders comment HTML as plain text and exposes supplied metadata and official links', () => {
  const text = '<img src=x onerror=alert(1)>'
  const { container } = render(Record, {
    record: {
      id: 'SAMPLE-008',
      text,
      posted: '2025-01-01',
      parent: 'parent',
      attachmentLinks: ['https://downloads.regulations.gov/sample/attachment_1.pdf'],
    },
  })
  expect(screen.getByText(text)).toBeTruthy()
  expect(container.querySelector('img')).toBeNull()
  expect(screen.getByText('Document parent')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Attachment file 1' }).getAttribute('href')).toContain(
    'downloads.regulations.gov',
  )
})

test('a card omits a zero attachment count and a document every card shares', () => {
  const record = {
    id: 'A-1',
    text: 'Words. '.repeat(100),
    parent: 'A-9',
    attachmentCount: 0,
    attachmentLinks: [],
  }
  const { container } = render(Record, {
    props: { record },
    context: new Map([['hideParent', (parent: string) => parent === 'A-9']]),
  })
  expect(screen.queryByText('Document A-9')).toBeNull()
  expect(screen.queryByText(/attachment/)).toBeNull()
  const snippet = container.querySelector('.snippet')!.textContent!.trim()
  expect(snippet.length).toBeGreaterThan(380)
  expect(snippet.length).toBeLessThanOrEqual(421)
})

test('choosing a dated bar emits an inclusive filter with the posted date field', async () => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  const filters: Filter[] = []
  render(Timeline, {
    records: example.records,
    dataset: example,
    index: indexMessages(example.messages),
    grouped: true,
    apply: (filter: Filter) => filters.push(filter),
  })
  await fireEvent.click(screen.getByRole('button', { name: /^Apr 1, 2025: 3 total/ }))
  expect(filters[0]).toMatchObject({ category: 'date', value: 'posted/2025-04-01/2025-04-01' })
})
