import { describe, expect, test } from 'vitest'
import { highlight } from '../src/highlight'
import { quotable, selectQuotes } from '../src/quotes'
import { isReference, normalizeTerm } from '../src/search'
import { topicLabels } from '../src/topic-labels'
import { compareWording } from '../src/variations'

const record = (id: string, text: string) => ({ id, text, attachmentLinks: [] })
// Far above what the linear code needs, far below what backtracking would take.
const limit = 1000

const elapsed = (run: () => unknown) => {
  const start = performance.now()
  run()
  return performance.now() - start
}

describe('long hostile input', () => {
  test('compares wording quickly when endings look almost like signatures', () => {
    for (const unit of ['NO...', 'A.', 'A-', "A'", 'Aa ', 'Thanks ', '-', '. ', '12345 '])
      for (const tail of ['1', 'x', ' x']) {
        const hostile = `${unit.repeat(Math.ceil(5000 / unit.length))}${tail}`
        const members = [record('1', 'Base.'), record('2', 'Base.'), record('3', `Base. ${hostile}`)]
        expect(
          elapsed(() => compareWording(members)),
          unit + tail,
        ).toBeLessThan(limit)
      }
  })

  test('selects quotes, labels topics and searches quickly', () => {
    for (const unit of ['a-', 'A. ', 'U.S. ', 'as a a-', 'I have been ', ', ', 'Ab ', '1 A ', 'S-2000-']) {
      const hostile = `${unit.repeat(Math.ceil(5000 / unit.length))} x`
      const spent = elapsed(() => {
        selectQuotes([record('1', hostile)], [{ representative: '1', members: ['1'] }], [])
        quotable(`I live ${unit.repeat(200)}`.slice(0, 199) + '.')
        topicLabels([{ id: 't', keywords: [hostile], color: '#000000' }])
        highlight(hostile, unit)
        isReference(hostile)
        normalizeTerm(hostile)
      })
      expect(spent, unit).toBeLessThan(limit)
    }
  })
})
