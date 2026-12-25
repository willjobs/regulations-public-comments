// Decode only character references. The returned string is always rendered as plain text.
const reference = /&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]*);/gi
const lineBreak = /<br\s*\/?>|<\/(?:p|div)>/gi
const blockStart = /<(?:p|div)>/gi
let decoder: HTMLTextAreaElement | undefined

/** The mark the library builder leaves where it removed a signature. */
export const signatureMark = '[signature removed]'

/** The text for quoting, searching and comparing, where the mark is not the writer's words. */
export const withoutSignatureMark = (text: string) => text.replaceAll(signatureMark, '').trimEnd()

export function formatCommentText(value: string): string {
  const decode = (text: string) =>
    text.replace(reference, (entity) => {
      decoder ??= document.createElement('textarea')
      decoder.innerHTML = entity
      return decoder.value
    })
  // Exported records sometimes encode an already encoded source fragment.
  return decode(decode(value)).replace(lineBreak, '\n').replace(blockStart, '').replace(/\r\n?/g, '\n')
}
