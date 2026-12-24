<script lang="ts">
  import type { CommentRecord } from './contracts'

  let {
    records,
    openPeak,
    coverage,
  }: {
    records: CommentRecord[]
    openPeak?: (day: string) => void
    coverage?: string
  } = $props()
  let canvas = $state<HTMLCanvasElement>()
  let width = $state(0)
  let height = $state(0)
  const dayMs = 86_400_000
  const format = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', timeZone: 'UTC' })
  let bins = $derived.by(() => {
    const dates = records.flatMap((record) => (record.posted ? Date.parse(record.posted) : []))
    if (!dates.length) return
    const [start, end] = dates.reduce(
      ([start, end], date) => [Math.min(start, date), Math.max(end, date)],
      [Infinity, -Infinity],
    )
    const days = Math.round((end - start) / dayMs) + 1
    const interval = Math.ceil(days / 45)
    const counts = Array<number>(Math.ceil(days / interval)).fill(0)
    for (const date of dates) counts[Math.floor((date - start) / dayMs / interval)]++
    const peak = Math.max(...counts)
    const peakDay =
      interval === 1 && counts.indexOf(peak) === counts.lastIndexOf(peak)
        ? start + counts.indexOf(peak) * dayMs
        : undefined
    return { start, end, interval, counts, peak, peakDay, dated: dates.length }
  })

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
    ctx.strokeStyle = '#dad3c5'
    for (const fraction of [0, 0.25, 0.5, 0.75, 1]) {
      const y = baseline - fraction * (baseline - 8)
      ctx.beginPath()
      ctx.moveTo(0, y)
      ctx.lineTo(width, y)
      ctx.stroke()
    }
    ctx.fillStyle = '#517953'
    for (const [index, count] of bins.counts.entries()) {
      const bar = (count / bins.peak) * (baseline - 8)
      ctx.fillRect(index * step, baseline - bar, Math.max(1, step - 2), bar)
    }
  })
</script>

{#if bins}
  <figure class="activity-preview">
    <figcaption>
      Posted comments · {bins.interval === 1 ? 'Daily' : `${bins.interval}-day bins`}
      {#if coverage}<span class="small muted activity-coverage">{coverage}</span>{/if}
    </figcaption>
    <div
      class="activity-graphic"
      bind:clientWidth={width}
      bind:clientHeight={height}
      role="img"
      aria-label={`${bins.dated} dated comments from ${format.format(bins.start)} to ${format.format(bins.end)}. Peak bin: ${bins.peak}.`}
    >
      <canvas bind:this={canvas} aria-hidden="true"></canvas>
    </div>
    <div class="activity-labels">
      <span>{format.format(bins.start)}</span>
      {#if bins.peakDay !== undefined && openPeak}
        {const day = $derived(bins.peakDay)}
        <button
          class="link"
          onclick={() => openPeak(new Date(day).toISOString().slice(0, 10))}
          aria-label={`View ${bins.peak} submissions posted on ${format.format(day)}`}
        >
          {format.format(day)} · {bins.peak.toLocaleString()}
        </button>
      {:else}
        <span>Peak {bins.peak.toLocaleString()}</span>
      {/if}
      <span>
        {format.format(bins.end)}
      </span>
    </div>
  </figure>
{:else}
  <p class="muted small">No posting dates are available in this snapshot.</p>
{/if}
