import { describe, expect, test } from 'vitest'
import { distinctExcerpts, exampleSentence, excerpt, excerptContext } from '../src/excerpt'
import { signatureMark } from '../src/comment-text'
import type { Dataset } from '../src/contracts'
import { clip, search } from '../src/selectors'

const context = excerptContext({
  title: 'Fictional orchard management regulations',
  source: 'https://www.regulations.gov/document/BLM-2025-0001-0001',
})
const body = 'The imaginary orchard feeds our whole valley through the winter.'

describe('excerpts', () => {
  test.each([
    'To whom it may concern, ',
    'Dear Director,\n',
    'Comments submitted by the Faketon Growers Circle\n',
    'RE: Fictional orchard rule\n',
    'Docket No. BLM-2025-0001; RIN 1004-AB12.\n',
    'Bureau of Land Management\nU.S. Department of the Interior\n',
    'I am writing to comment on the proposed Fictional Orchard Management Regulations. ',
    'Thank you for the opportunity to comment.<br/>',
  ])('skips the opening %j', (opening) => {
    expect(excerpt(opening + body, context)).toBe(body)
  })

  test('keeps a stance that names the rule, and falls back to the start', () => {
    const stance = 'I strongly oppose this fictional rule.'
    expect(excerpt(stance, context)).toBe(stance)
    expect(excerpt('Dear Sir', context)).toBe('Dear Sir')
  })

  test('breaks at a word and gives one example sentence', () => {
    expect(clip('alpha bravo charlie', 14)).toBe('alpha bravo…')
    expect(clip('alpha bravo', 11)).toBe('alpha bravo')
    expect(clip('a'.repeat(20), 8)).toBe('aaaaaaaa…')
    expect(exampleSentence(`Hello,\n${body} A second sentence follows.`, context)).toBe(body)
  })

  test('tells rows with the same opening apart', () => {
    const shared = 'Our invented orchard keeps the valley fed and working through every season of the year. '
    const rows = distinctExcerpts(
      [`${shared}Please keep the north gate open.`, `${shared}Please close the south gate.`, undefined],
      context,
      60,
    )
    expect(rows[0]).not.toBe(rows[1])
    expect(rows[0]).toContain('keep the north')
    expect(rows[1]).toContain('close the south')
    expect(rows[2]).toBe('')
    expect(distinctExcerpts([body, body], context)).toEqual([`“${body}”`, `“${body}” (version 2)`])
  })
})

test('never quotes or searches the mark left by a removed signature', () => {
  const text = `The imaginary wetlands should stay protected for everyone here.\n${signatureMark}`
  expect(excerpt(text, [])).toBe('The imaginary wetlands should stay protected for everyone here.')
  expect(exampleSentence(text, [])).not.toContain('signature')
  expect(excerpt(signatureMark, [])).toBe('')
  const record = { id: 'SYN-1', text, attachmentLinks: [] }
  const dataset = { smartQueries: {} } as unknown as Dataset
  expect(search(dataset, [record], 'exact', 'signature removed')).toEqual([])
  expect(search(dataset, [record], 'exact', 'wetlands')).toEqual([record])
})

describe('excerpts of comments with attachment text', () => {
  test('pass over a note that a file is attached, headings and marks', () => {
    const text = `See attached file(s)\n\n[Attachment text]\n[contact block removed]\n\nDear Director:\n${body}\n[signature removed]`
    expect(excerpt(text, context)).toBe(body)
    expect(exampleSentence(text, context)).toBe(body)
  })

  test('keep submitted text that says more than that', () => {
    const own = 'We oppose closing the imaginary orchard to our growers.'
    const text = `${own}\n\n[Attachment 1 text]\n${body}`
    expect(excerpt(text, context, 200)).toBe(`${own} ${body}`)
  })
})
