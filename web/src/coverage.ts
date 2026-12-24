import type { Dataset } from './contracts'

export function snapshotSourceTotal(dataset?: Dataset): number | undefined {
  if (dataset?.origin !== 'snapshot') return
  const total = dataset.provenance?.sourceTotal
  if (typeof total === 'number' && Number.isSafeInteger(total) && total >= dataset.records.length)
    return total

  // Older automatically published snapshots recorded the denominator in this generated sentence.
  const sample =
    /The analysis samples (\d[\d,]*) of (\d[\d,]*) published submissions, drawn from date windows/.exec(
      dataset.description,
    )
  if (!sample) return
  const sampleSize = Number(sample[1].replaceAll(',', ''))
  const published = Number(sample[2].replaceAll(',', ''))
  if (
    sampleSize === dataset.provenance?.recordLimit &&
    Number.isSafeInteger(published) &&
    published >= sampleSize
  )
    return published
}

export function publishedCoverage(loaded: number, total?: number): string {
  const label = loaded === 1 ? 'published comment' : 'published comments'
  if (total === loaded) return `${loaded.toLocaleString()} ${label} on one document at snapshot time`
  return total === undefined
    ? `${loaded.toLocaleString()} loaded from one document · Source total unavailable`
    : `Sample of ${loaded.toLocaleString()} from ${total.toLocaleString()} published comments on one document`
}
