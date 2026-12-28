import type { Dataset, FullAnalysis } from './contracts'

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

export type SampleKind = 'complete' | 'random-sample' | 'legacy-sample'

/** Say whether loaded records are a whole document, a random sample or an older date-window sample. */
export function sampleKind(dataset?: Dataset): SampleKind {
  if (dataset?.provenance?.randomSample === true && dataset.origin === 'live') return 'random-sample'
  const total = snapshotSourceTotal(dataset)
  if (!dataset || total === undefined || total <= dataset.records.length) return 'complete'
  return dataset.provenance?.sampling === 'random' ? 'random-sample' : 'legacy-sample'
}

export const postedNote =
  'Posted dates show when the agency published comments, not when people submitted them.'
export const legacyNote = 'This older sample cannot show daily activity.'

export function publishedCoverage(loaded: number, total?: number): string {
  const label = loaded === 1 ? 'published comment' : 'published comments'
  if (total === loaded) return `${loaded.toLocaleString()} ${label} on one document at snapshot time`
  return total === undefined
    ? `${loaded.toLocaleString()} loaded from one document · Source total unavailable`
    : `Sample of ${loaded.toLocaleString()} from ${total.toLocaleString()} published comments on one document`
}

export const attachmentsOutside = 'Attachment contents are outside this analysis.'

/** What an analysis of every comment did with attachments. */
export function attachmentNote(full: Pick<FullAnalysis, 'attachmentText'>): string {
  if (!full.attachmentText) return attachmentsOutside
  const { files, unreadable } = full.attachmentText
  const included = `Includes text from ${files.toLocaleString('en-US')} ${files === 1 ? 'attachment' : 'attachments'}`
  return unreadable
    ? `${included}; ${unreadable.toLocaleString('en-US')} could not be read, such as scanned images.`
    : `${included}.`
}

/** Name the span a peak covers, so that a busiest week is not read as a busiest day. */
export const busiest = (days: number) =>
  days === 1 ? 'Busiest day' : days === 7 ? 'Busiest week' : `Busiest ${days} days`
