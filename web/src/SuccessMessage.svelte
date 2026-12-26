<script lang="ts">
  import type { Snippet } from 'svelte'

  /** A confirmation that goes away by itself. Time counts only while the page is visible. */
  let {
    children,
    ondone,
    element = $bindable(),
  }: { children: Snippet; ondone: () => void; element?: HTMLParagraphElement } = $props()
  const shownFor = 10_000

  $effect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const start = () => {
      clearTimeout(timer)
      if (!document.hidden) timer = setTimeout(() => ondone(), shownFor)
    }
    start()
    document.addEventListener('visibilitychange', start)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', start)
    }
  })
</script>

<p class="success" tabindex="-1" bind:this={element}>
  <span aria-hidden="true">✓</span>
  {@render children()}
</p>
