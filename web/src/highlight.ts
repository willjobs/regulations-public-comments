// Final sigma lowercases by context, so compare both forms as one letter.
const fold = (text: string) => text.toLocaleLowerCase().replaceAll('ς', 'σ')

/** Find case-insensitive literal matches and return their offsets in the original text. */
export function matchRanges(text: string, query: string): [start: number, end: number][] {
  const needle = fold(query.trim())
  if (!needle) return []
  let folded = fold(text)
  let starts: number[] | undefined
  let ends: number[] | undefined
  // Lowercasing can lengthen a character, such as a dotted capital I. Map offsets back then.
  if (folded.length !== text.length) {
    folded = ''
    starts = []
    ends = []
    let offset = 0
    for (const character of text) {
      const lower = fold(character)
      for (let i = 0; i < lower.length; i++) {
        starts.push(offset)
        ends.push(offset + character.length)
      }
      folded += lower
      offset += character.length
    }
  }
  const ranges: [number, number][] = []
  for (let at = folded.indexOf(needle); at >= 0; at = folded.indexOf(needle, at + needle.length))
    ranges.push([starts ? starts[at] : at, ends ? ends[at + needle.length - 1] : at + needle.length])
  return ranges
}

export function highlight(text: string, query: string) {
  const parts: { text: string; match: boolean }[] = []
  let last = 0
  for (const [start, end] of matchRanges(text, query)) {
    if (start < last) continue
    if (start > last) parts.push({ text: text.slice(last, start), match: false })
    parts.push({ text: text.slice(start, end), match: true })
    last = end
  }
  if (last < text.length) parts.push({ text: text.slice(last), match: false })
  return parts
}
