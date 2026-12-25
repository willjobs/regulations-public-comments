// Decode only character references. The returned string is always rendered as plain text.
const reference = /&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]*);/gi
const lineBreak = /<br\s*\/?>|<\/(?:p|div)>/gi
const blockStart = /<(?:p|div)>/gi
let decoder: HTMLTextAreaElement | undefined

/** The mark the library builder leaves where it removed a signature. */
export const signatureMark = '[signature removed]'

/** The line the library builder puts before the text of an attachment. */
export const attachmentHeading = /^\[Attachment (?:\d+ )?text\]$/m

// Everything else the library builder writes into the text of a comment.
const libraryMarks =
  /\[(?:signature removed|contact block removed|Text continues in the official record|Attachment (?:\d+ )?text)\]/g

/** The text for quoting, searching and comparing, where the marks are not the writer's words. */
export const withoutSignatureMark = (text: string) => text.replace(libraryMarks, '').trimEnd()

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
