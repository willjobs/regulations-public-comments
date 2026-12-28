import { cleanup, fireEvent, render, screen } from '@testing-library/svelte'
import { afterEach, describe, expect, test } from 'vitest'
import type { CommentRecord, Message, Topic } from '../src/contracts'
import { commentPeriod, dateFilterLabel, formatDay, readableDates } from '../src/docket'
import DocketFacts from '../src/DocketFacts.svelte'
import { example } from '../src/fixture'
import QuoteCard from '../src/QuoteCard.svelte'
import { quotable, selectQuotes } from '../src/quotes'

afterEach(cleanup)

describe('docket facts', () => {
  test('compares the closing date with the current Eastern date', () => {
    // 03:30 UTC on July 14 is still July 13 in New York.
    expect(commentPeriod('2026-07-13', new Date('2026-07-14T03:30:00Z'))).toBe('Comments close July 13, 2026')
    expect(commentPeriod('2026-07-13', new Date('2026-07-14T05:00:00Z'))).toBe(
      'Comments closed July 13, 2026',
    )
  })

  test('names a later rule without calling it final', () => {
    const { container } = render(DocketFacts, {
      dataset: {
        ...example,
        source: 'https://www.regulations.gov/document/SYN-2026-0001-0001',
        officialStatus: {
          documentType: 'Proposed Rule',
          commentEnd: '2026-07-13',
          laterRule: { id: 'SYN-2026-0001-0009', title: '<b>Water rule</b>', posted: '2026-09-01' },
        },
      },
      now: new Date('2026-12-01T00:00:00Z'),
    })
    expect(container.textContent).toContain('Agency: SYN')
    expect(container.textContent).toContain('Comments closed July 13, 2026')
    expect(container.textContent).toContain('A rule was posted in this docket on September 1, 2026')
    expect(container.textContent).not.toMatch(/final/i)
    expect(screen.getByRole('link', { name: '<b>Water rule</b>' }).getAttribute('href')).toBe(
      'https://www.regulations.gov/document/SYN-2026-0001-0009',
    )
  })
})

const good = 'As a rancher on leased ground, I need the grazing schedule to be known before spring turnout.'
const record = (id: string, text: string, extra: Partial<CommentRecord> = {}): CommentRecord => ({
  id,
  text,
  attachmentLinks: [],
  ...extra,
})
const single = (id: string, topic?: string): Message => ({ representative: id, members: [id], topic })

describe('readable dates', () => {
  test('formats a calendar date without shifting it and leaves anything else alone', () => {
    expect(formatDay('2026-12-22', 'short')).toBe('Dec 22, 2026')
    expect(formatDay('2026-01-01')).toBe('January 1, 2026')
    expect(formatDay('2026-01-01', 'axis')).toBe('Jan 1')
    for (const value of ['', 'soon', '2026-02-30', '2026-13-01', '2026-12-22T10:00:00Z'])
      expect(formatDay(value, 'short')).toBe(value)
  })

  test('names a date filter and the dates inside generated text', () => {
    expect(dateFilterLabel('posted', '2026-12-10')).toBe('Posted Dec 10, 2026')
    expect(dateFilterLabel('received', '2026-12-01', '2026-12-10')).toBe(
      'Received Dec 1, 2026 to Dec 10, 2026',
    )
    expect(readableDates('Collected on 2026-12-26 from EPA-HQ-OW-2005-0011.')).toBe(
      'Collected on Dec 26, 2026 from EPA-HQ-OW-2005-0011.',
    )
  })
})

describe('quote selection', () => {
  test('accepts whole first-person experience sentences only', () => {
    expect(quotable(good)).toBe(true)
    for (const sentence of [
      'My family has hunted here for four generations and we would like that to continue.',
      'I have lived beside this allotment for thirty years and watched the creek change.',
    ])
      expect(quotable(sentence)).toBe(true)
    for (const sentence of [
      'As a rancher, I agree.',
      'The agency should publish the grazing schedule well before the spring turnout date arrives.',
      'As a rancher, I have posted the details at www.example.org for anyone who would like them.',
      'As a rancher, please call me at (555) 123-4567 if the schedule for turnout should change.',
      'As a rancher, write to me at person@example.invalid about the spring turnout schedule.',
      'Dear Director, as a rancher I need the grazing schedule to be known before spring turnout.',
      'My name is Sample Person and my family has grazed cattle on this allotment for decades.',
      'As a rancher I rely on 43 CFR 4100 when planning the spring turnout for our small herd.',
      'I am writing to say that my family depends on the grazing schedule for spring turnout.',
      'AS A RANCHER, I NEED THE GRAZING SCHEDULE TO BE KNOWN BEFORE THE SPRING TURNOUT.',
      'My family thinks this damn schedule makes it very hard to plan the spring turnout.',
      'My family &nbsp; needs the grazing schedule to be known before the spring turnout begins.',
      'my family needs the grazing schedule to be known before the spring turnout begins.',
    ])
      expect(quotable(sentence), sentence).toBe(false)
  })

  test('leaves out towns, street addresses and ages, keeping states and regions', () => {
    for (const sentence of [
      'I live outside Exampleville, UT and my family grazes cattle on the allotment there.',
      'I live in Sample Springs, Colorado and depend on the grazing schedule every spring.',
      'As a rancher near St. Example, New Mexico, I plan our turnout around this schedule.',
      'As a resident of New York, New York, I want the grazing schedule to stay public.',
      'As a hunter living in Washington, D.C. I still travel west to follow the elk herds.',
      'I live at 1425 North Juniper Ridge Road and the allotment starts at our back fence.',
      'My family ranches from 88 County Road 12, where the allotment meets our hay meadow.',
      'My family gets mail at P.O. Box 41 and has grazed this allotment for many decades.',
      'I live in Example UT 84532 and walk the allotment fence line most spring evenings.',
      'As a rancher who is 72 years old, I need to know the grazing schedule before spring.',
      'I have lived beside this creek for all of my 72 years and watched it slowly change.',
      'I am 34 and my family has grazed cattle on this allotment since before I could ride.',
      'I\u2019m now 68, and I have hunted the breaks below this allotment for most of my life.',
      'My family moved here at age 12 and I have watched the spring turnout ever since then.',
      'As a retired teacher in my seventies, I still walk the allotment trail every spring.',
      'I have hunted here since I was a seventy-two-year-old newcomer with plenty of time.',
    ])
      expect(quotable(sentence), sentence).toBe(false)
    for (const sentence of [
      'I live in Wyoming and depend on the grazing schedule being known before spring turnout.',
      'My family has ranched in northern Colorado and the schedule shapes our whole spring.',
      'As a hunter in Montana, Idaho and Wyoming, I follow the grazing schedule every spring.',
      'As a rancher in Idaho, Montana would be my second choice if this schedule ever changed.',
      'I have lived here for 30 years and the spring turnout schedule has always been public.',
      'My family has grazed 140 head on this allotment over all of the 12 seasons we had it.',
      'I am 100% sure that my family needs the grazing schedule before the spring turnout.',
      'I am twenty miles from the allotment and my family checks the schedule every spring.',
    ])
      expect(quotable(sentence), sentence).toBe(true)
  })

  test('rotates topics, prefers examples and skips groups, attachments and near-duplicates', () => {
    const sentence = (subject: string) =>
      `As a teacher, I take my students to study the ${subject} beside our town every spring.`
    const topics: Topic[] = [
      { id: 'a', keywords: ['creek'], color: '#000000', examples: ['a2'] },
      { id: 'b', keywords: ['prairie'], color: '#000000' },
    ]
    const records = [
      record('a1', `Hello there. ${sentence('creek and its many small frogs')}`),
      record('a2', 'My family has fished the narrow creek below the mill since before I was born.'),
      record('b1', 'I grew up on the prairie north of town and still walk the fence line each fall.'),
      record('b2', 'I grew up on the prairie north of town and still walk the fence line each fall!'),
      record('g1', good),
      record('t1', good, { attachmentTextIncluded: true }),
      record('w1', good, { withdrawn: true }),
    ]
    const messages: Message[] = [
      single('a1', 'a'),
      single('a2', 'a'),
      single('b1', 'b'),
      single('b2', 'b'),
      { representative: 'g1', members: ['g1', 'g2'], groupId: 'g' },
      single('t1'),
      single('w1'),
    ]
    const quotes = selectQuotes(records, messages, topics)
    expect(quotes.map((quote) => quote.id)).toEqual(['a2', 'b1', 'a1'])
    expect(selectQuotes(records, messages, topics)).toEqual(quotes)
    expect(selectQuotes([], messages, topics)).toEqual([])
  })

  test('reads the comment in place and cycles quotes', async () => {
    const records = new Map([
      ['a', record('a', `${good} More detail follows.`)],
      ['b', record('b', 'Second comment.')],
    ])
    render(QuoteCard, {
      quotes: [
        { id: 'a', text: good },
        { id: 'b', text: 'My family also has a second point.' },
      ],
      records,
    })
    expect(screen.getByText(/Not a summary of opinion/)).toBeTruthy()
    await fireEvent.click(screen.getByRole('button', { name: 'Read this comment' }))
    expect(screen.getByText(/More detail follows/)).toBeTruthy()
    await fireEvent.click(screen.getByRole('button', { name: 'Show another' }))
    expect(screen.getByText('“My family also has a second point.”')).toBeTruthy()
    expect(screen.queryByText(/More detail follows/)).toBeNull()
  })
})
