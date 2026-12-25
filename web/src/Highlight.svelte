<script lang="ts">
  import { highlight } from './highlight'

  let { text, query = '' }: { text: string; query?: string } = $props()
  let parts = $derived(highlight(text, query))
</script>

<!-- Comment text keeps its whitespace, so the markup adds none between the parts. -->
<!-- prettier-ignore -->
{#each parts as part, i (i)}{#if part.match}<mark>{part.text}</mark>{:else}{part.text}{/if}{/each}
