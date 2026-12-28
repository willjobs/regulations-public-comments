<script lang="ts">
  import type { CommentRecord, PostedCounts } from './contracts'
  import { formatDay } from './docket'
  import { busiest, legacyNote, postedNote, type SampleKind } from './coverage'

  let {
    records,
    openPeak,
    coverage,
    sample = 'complete',
    postedCounts,
  }: {
    records: CommentRecord[]
    openPeak?: (day: string) => void
    coverage?: string
    sample?: SampleKind
    postedCounts?: PostedCounts
  } = $props()
  let canvas = $state<HTMLCanvasElement>()
  let width = $state(0)
  let height = $state(0)
  let labelWidth = $state(0)
  const dayMs = 86_400_000
  const axisDay = (time: number) => formatDay(new Date(time).toISOString().slice(0, 10), 'axis')
  let totals = $derived(sample === 'random-sample' ? postedCounts : undefined)
  let sampled = $derived(sample === 'random-sample' && !totals)
  let noun = $derived(totals ? 'published' : sampled ? 'sampled' : 'dated')
  let bins = $derived.by(() => {
    const days: [number, number][] = totals
      ? totals.map(([day, count]) => [Date.parse(day), count])
      : records.flatMap((record) => (record.posted ? [[Date.parse(record.posted), 1]] : []))
    if (!days.length) return
    const [start, end] = days.reduce(
      ([start, end], [date]) => [Math.min(start, date), Math.max(end, date)],
      [Infinity, -Infinity],
    )
    const span = Math.round((end - start) / dayMs) + 1
    const interval = Math.ceil(span / 45)
    const counts = Array<number>(Math.ceil(span / interval)).fill(0)
    let dated = 0
    for (const [date, count] of days) {
      counts[Math.floor((date - start) / dayMs / interval)] += count
      dated += count
    }
    const peak = Math.max(...counts)
    const peakIndex = counts.indexOf(peak) === counts.lastIndexOf(peak) ? counts.indexOf(peak) : undefined
    const peakDay = interval === 1 && peakIndex !== undefined ? start + peakIndex * dayMs : undefined
    return { start, end, interval, counts, peak, peakIndex, peakDay, dated }
  })
  // A sample's busiest day says little about the published peak, so samples label none.
  let labelled = $derived(sampled ? undefined : bins?.peakIndex)
  let tied = $derived(!sampled && !!bins && bins.peakIndex === undefined)
  // The label sits in space above the bars, which a button makes tall enough to tap.
  let headroom = $derived(labelled === undefined ? 8 : openPeak && bins?.peakDay !== undefined ? 46 : 22)
  let labelLeft = $derived(
    bins && labelled !== undefined
      ? Math.max(
          0,
          Math.min(width - labelWidth, ((labelled + 0.5) * width) / bins.counts.length - labelWidth / 2),
        )
      : 0,
  )

  // The published totals count every comment, so a sample's coverage would contradict the chart.
  let note = $derived(
    totals && bins ? `Covers all ${bins.dated.toLocaleString()} published comments` : coverage,
  )

  $effect(() => {
    if (!bins || !canvas || !width || !height) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    const ratio = window.devicePixelRatio || 1
    canvas.width = width * ratio
    canvas.height = height * ratio
    ctx.scale(ratio, ratio)
    const baseline = height - 6
    const step = width / bins.counts.length
    ctx.strokeStyle = '#e3b488'
    for (const fraction of [0, 0.25, 0.5, 0.75, 1]) {
      const y = baseline - fraction * (baseline - headroom)
      ctx.beginPath()
      ctx.moveTo(0, y)
      ctx.lineTo(width, y)
      ctx.stroke()
    }
    ctx.fillStyle = '#8c1d58'
    for (const [index, count] of bins.counts.entries()) {
      const bar = (count / bins.peak) * (baseline - headroom)
      ctx.fillRect(index * step, baseline - bar, Math.max(1, step - 2), bar)
    }
  })
</script>

{#if sample === 'legacy-sample'}
  <p class="muted small activity-preview">{legacyNote}</p>
{:else if bins}
  <figure class="activity-preview">
    <figcaption>
      {totals ? 'Published comments' : sampled ? 'Sampled comments' : 'Posted comments'} · {bins.interval ===
      1
        ? 'Each bar is one day'
        : `Each bar is ${bins.interval} days`}{tied
        ? ` · ${busiest(bins.interval)} (tied): ${bins.peak.toLocaleString()}`
        : ''}
      {#if note}<span class="small muted activity-coverage">{note}</span>{/if}
    </figcaption>
    <div class="activity-plot">
      <div
        class="activity-graphic"
        bind:clientWidth={width}
        bind:clientHeight={height}
        role="img"
        aria-label={`${bins.dated} ${noun} comments from ${axisDay(bins.start)} to ${axisDay(bins.end)}.${sampled ? '' : ` ${busiest(bins.interval)}: ${bins.peak} comments.`}`}
      >
        <canvas bind:this={canvas} aria-hidden="true"></canvas>
      </div>
      {#if labelled !== undefined}
        <div class="activity-peak" style:left={`${labelLeft}px`} bind:offsetWidth={labelWidth}>
          {#if bins.peakDay !== undefined && openPeak}
            {const day = $derived(bins.peakDay)}
            <button
              class="link"
              onclick={() => openPeak(new Date(day).toISOString().slice(0, 10))}
              aria-label={`${busiest(1)}: view ${bins.peak} ${bins.peak === 1 ? 'comment' : 'comments'} posted on ${axisDay(day)}`}
            >
              {busiest(1)} · {axisDay(day)} · {bins.peak.toLocaleString()}
            </button>
          {:else}
            <span>{busiest(bins.interval)} · {bins.peak.toLocaleString()}</span>
          {/if}
        </div>
      {/if}
    </div>
    <div class="activity-labels">
      <span>{axisDay(bins.start)}</span>
      <span>{axisDay(bins.end)}</span>
    </div>
    <p class="muted small posted-note">{postedNote}</p>
  </figure>
{:else}
  <p class="muted small">No posting dates are available in this snapshot.</p>
{/if}
