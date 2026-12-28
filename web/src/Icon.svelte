<script lang="ts">
  type Name = 'overview' | 'timeline' | 'wording' | 'topics' | 'comments' | 'menu'
  let { name }: { name: Name } = $props()

  const paths: Record<Name, string> = {
    overview: 'M4 4h16v6H4z M4 14h7v6H4z M14 14h6v6h-6z',
    timeline: 'M4 20h16 M7 20v-6 M12 20V5 M17 20v-9',
    // Two copies of a page, one behind the other.
    wording: 'M9 9h11v11H9z M5 15H4V4h11v1 M12.5 13h4 M12.5 16.5h4',
    topics:
      'M5 8a3 3 0 1 0 6 0a3 3 0 1 0-6 0 M14 9.5a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0 M9.5 17a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0',
    comments: 'M4 5h16v11h-9l-5 4v-4H4z',
    menu: 'M4 7h16 M4 12h16 M4 17h16',
  }
</script>

<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
  <path d={paths[name]} />
</svg>
