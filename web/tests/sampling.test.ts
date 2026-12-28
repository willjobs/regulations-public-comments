import { cleanup, fireEvent, render, screen } from '@testing-library/svelte'
import { afterEach, describe, expect, test, vi } from 'vitest'
import ActivityPreview from '../src/ActivityPreview.svelte'
import type { Dataset, PostedCounts } from '../src/contracts'
import { sampleKind } from '../src/coverage'
import { summarizeFindings } from '../src/findings'
import { indexMessages, type Filter } from '../src/selectors'
import { readSnapshot } from '../src/snapshot'
import Timeline from '../src/Timeline.svelte'
import example from './fixtures/snapshot.json'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const counts: PostedCounts = [
  ['2025-04-01', 1000],
  ['2025-04-02', 1200],
  ['2025-04-05', 4252],
]

function snapshot(sampling: 'random' | undefined, postedCounts = counts) {
  const value = structuredClone(example)
  Object.assign(value.dataset.provenance, { sourceTotal: 6452, ...(sampling ? { sampling } : {}) })
  if (sampling) Object.assign(value.dataset, { postedCounts })
  return value
}

const resizeObserver = () =>
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )

function timeline(dataset: Dataset, filtered = false, apply = (filter: Filter) => void filter) {
  return render(Timeline, {
    records: dataset.records,
    dataset,
    index: indexMessages(dataset.messages),
    grouped: true,
    filtered,
    apply,
  })
}

describe('sampled snapshots', () => {
  test('classifies complete, random and older date-window samples', () => {
    expect(sampleKind(readSnapshot(snapshot('random')))).toBe('random-sample')
    expect(sampleKind(readSnapshot(snapshot(undefined)))).toBe('legacy-sample')
    expect(sampleKind(readSnapshot(structuredClone(example)))).toBe('complete')
    expect(sampleKind()).toBe('complete')
  })

  test('validates posted counts and the sampling method', () => {
    expect(readSnapshot(snapshot('random')).postedCounts).toEqual(counts)
    for (const bad of [
      [
        ['2025-04-02', 1],
        ['2025-04-01', 6451],
      ],
      [
        ['2025-04-01', 1],
        ['2025-04-01', 6451],
      ],
      [['2025-04-01', 6451]],
      [
        ['2025-04-01', 0],
        ['2025-04-02', 6452],
      ],
      [['April 1', 6452]],
    ])
      expect(() => readSnapshot(snapshot('random', bad as PostedCounts))).toThrow(/Invalid Explorer/)
    const unknown = snapshot('random')
    Object.assign(unknown.dataset.provenance, { sampling: 'window' })
    expect(() => readSnapshot(unknown)).toThrow(/Invalid Explorer/)
    const uncounted = structuredClone(example)
    Object.assign(uncounted.dataset, { postedCounts: counts })
    expect(() => readSnapshot(uncounted)).toThrow(/Invalid Explorer/)
  })

  test('accepts docket status only for a rule in the same docket', () => {
    const value = structuredClone(example)
    const status = {
      documentType: 'Proposed Rule',
      commentEnd: '2025-06-01',
      laterRule: { id: 'SYN-2025-0001-0009', title: 'Water rule', posted: '2025-07-01' },
    }
    Object.assign(value.dataset, { officialStatus: status })
    expect(readSnapshot(value).officialStatus).toEqual(status)
    for (const bad of [
      { ...status, laterRule: { ...status.laterRule, id: 'SYN-2025-0002-0009' } },
      { ...status, commentEnd: 'soon' },
      { ...status, stance: 'none' },
      { documentType: '' },
    ]) {
      Object.assign(value.dataset, { officialStatus: bad })
      expect(() => readSnapshot(value)).toThrow(/Invalid Explorer/)
    }
  })

  test('takes date findings from published totals only for an unfiltered random sample', () => {
    const dataset = readSnapshot(snapshot('random'))
    const input = {
      records: dataset.records,
      index: indexMessages(dataset.messages),
      grouped: true,
      postedEvidence: true,
    }
    const dates = (options: object) =>
      summarizeFindings({ ...input, ...options }).filter((finding) => finding.family === 'activity')
    const [peak] = dates({ sample: 'random-sample', postedCounts: counts })
    expect(peak.text).toBe('Apr 5, 2025 was the busiest single day, with 4,252 of 6,452 published comments.')
    // The sample holds nothing from that day, so the action cannot open an empty filter.
    expect(peak.evidence).toEqual({ kind: 'dates' })
    expect(peak.method).toContain('The sample has no comments posted that day.')
    expect(dates({ sample: 'random-sample' })).toEqual([])
    expect(dates({ sample: 'legacy-sample', postedCounts: counts })).toEqual([])
    for (const finding of summarizeFindings({ ...input, sample: 'legacy-sample' }))
      expect(finding.text).toContain('sampled')
  })

  test('charts published totals, then only sampled comments once filtered', async () => {
    resizeObserver()
    const dataset = readSnapshot(snapshot('random'))
    const filters: Filter[] = []
    timeline(dataset, false, (filter) => void filters.push(filter))
    await fireEvent.click(screen.getByRole('button', { name: /^Apr 5, 2025: 4252 total/ }))
    expect(filters[0]).toMatchObject({ value: 'posted/2025-04-05/2025-04-05' })
    // The label on the peak bar, which also selects it. Published totals are one series, so no legend.
    expect(
      screen.getByRole('button', { name: 'Busiest day · Apr 5 · 4,252 published comments' }),
    ).toBeTruthy()
    expect(document.querySelector('.legend')).toBeNull()
    expect(screen.getByText(/when the agency published comments/)).toBeTruthy()
    cleanup()
    timeline(dataset, true)
    expect(screen.queryByRole('button', { name: /4252 total/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Busiest/ })).toBeNull()
    expect(screen.getByText('This chart counts sampled comments only.')).toBeTruthy()
  })

  test('says the published chart covers every comment, not the sample', () => {
    resizeObserver()
    const dataset = readSnapshot(snapshot('random'))
    render(ActivityPreview, {
      records: dataset.records,
      sample: 'random-sample',
      postedCounts: counts,
      coverage: 'Sample of 3 from 6,452 published comments on one document',
    })
    expect(screen.getByText('Covers all 6,452 published comments')).toBeTruthy()
    expect(screen.queryByText(/Sample of/)).toBeNull()
  })

  test('names each ticked bar with its visible date outside any parentheses', () => {
    resizeObserver()
    const { container } = timeline(readSnapshot(snapshot('random')))
    const ticked = [...container.querySelectorAll('button.bar')].filter((bar) => bar.querySelector('small'))
    expect(ticked.length).toBeGreaterThan(0)
    // Accessibility checkers ignore parenthesised parts of a name.
    for (const bar of ticked)
      expect(bar.getAttribute('aria-label')!.replace(/\([^()]*\)/g, '')).toContain(
        bar.querySelector('small')!.textContent,
      )
  })

  test('shows no daily activity for an older sample', () => {
    resizeObserver()
    const dataset = readSnapshot(snapshot(undefined))
    const { container } = timeline(dataset)
    expect(screen.getByText('This older sample cannot show daily activity.')).toBeTruthy()
    expect(container.querySelector('.bar')).toBeNull()
    cleanup()
    const preview = render(ActivityPreview, { records: dataset.records, sample: 'legacy-sample' })
    expect(preview.container.querySelector('figure')).toBeNull()
  })
})
