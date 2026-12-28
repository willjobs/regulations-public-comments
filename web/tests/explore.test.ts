import { cleanup, fireEvent, render, screen } from '@testing-library/svelte'
import { afterEach, describe, expect, test, vi } from 'vitest'
import type { CommentRecord, Topic } from '../src/contracts'
import { highlight, matchRanges } from '../src/highlight'
import Record from '../src/Record.svelte'
import { pickRandom } from '../src/selectors'
import { readSnapshot } from '../src/snapshot'
import { topicLabels } from '../src/topic-labels'
import { compareWording, maxVariationMembers } from '../src/variations'
import example from './fixtures/snapshot.json'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const topic = (id: string, ...keywords: string[]): Topic => ({ id, keywords, color: '#000000' })
const record = (id: string, text?: string): CommentRecord => ({ id, text, attachmentLinks: [] })

describe('topic labels', () => {
  const topics = [
    topic('a', 'public', 'lands', 'blm', 'wealthy', 'blm lands', 'just'),
    topic('b', 'grazing', 'public', 'land', 'public lands', 'health', 'lands'),
    topic('c', 'bison', 'grazing', 'american', 'prairie', 'livestock', 'native'),
    topic('d', 'tribal', 'land', 'land health', 'health', 'permit', 'blm'),
  ]

  test('prefers distinctive words, folds plurals and drops filler', () => {
    expect([...topicLabels(topics).values()]).toEqual([
      'public · wealthy',
      'grazing · public',
      'bison · american · prairie · livestock',
      'tribal · permit',
    ])
    expect(topicLabels(topics)).toBe(topicLabels(topics))
    expect(topicLabels([topic('a', 'rule', 'rules', 'rule changes', 'water')]).get('a')).toBe('rule · water')
  })

  test('uses the names that the analysis gives', () => {
    const named = [
      { ...topic('a', 'water'), name: 'Duration of status' },
      { ...topic('b', 'water'), name: 'Duration of status' },
      topic('c', 'water'),
    ]
    expect([...topicLabels(named).values()]).toEqual([
      'Duration of status',
      'Duration of status (2)',
      'water',
    ])
  })

  test('is never empty and never identical between topics', () => {
    const same = [topic('a', 'water'), topic('b', 'water'), topic('c', 'just', 'like')]
    const labels = [...topicLabels(same).values()]
    expect(labels).toEqual(['water', 'water (2)', 'just · like'])
    expect(new Set(labels).size).toBe(3)
  })
})

describe('topic examples', () => {
  const snapshot = (examples: unknown) => {
    const value = structuredClone(example)
    Object.assign(value.dataset.topics[0], { examples })
    return value
  }

  test('accepts only representatives assigned to that topic', () => {
    const [first] = example.dataset.topics
    const own = example.dataset.messages.find((message) => message.topic === first.id)!
    expect(readSnapshot(snapshot([own.representative])).topics[0].examples).toEqual([own.representative])
    const other = example.dataset.messages.find((message) => message.topic !== first.id)!
    for (const bad of [
      [],
      [other.representative],
      ['SYN-MISSING'],
      [own.representative, own.representative],
      'SYN',
    ])
      expect(() => readSnapshot(snapshot(bad))).toThrow(/Invalid Explorer snapshot/)
  })
})

describe('wording differences', () => {
  const base = 'Please keep the grazing schedule public. Ranch families rely on it.'

  test('counts identical submissions and lists distinct edits, not signatures', () => {
    const members = [
      record('1', base),
      record('2', base.replace('. ', '.  ')),
      record('3', `${base} Sincerely, Jordan Sample`),
      record('4', `${base} Sincerely, Casey Example`),
      record('5', base.replace('public', 'open to everyone')),
      record('6', base.replace('public', 'open to everyone')),
      record('7', base.replace('Ranch families', 'Small ranch families')),
      record('8'),
    ]
    const result = compareWording(members, '1')
    expect(result).toMatchObject({ identical: 2, compared: 7, capped: false })
    expect(result.differences).toEqual([
      { removed: 'public.', added: 'open to everyone.', count: 2 },
      { removed: 'Ranch', added: 'Small ranch', count: 1 },
    ])
  })

  test('treats closings, names, places and postcodes as a signature, but not longer additions', () => {
    const signed = (ending: string) =>
      compareWording([record('1', base), record('2', base), record('3', `${base} ${ending}`)]).differences
    for (const ending of [
      'Thank you, Jordan Sample, Example City, UT 84532',
      'Best, Casey Q. Example',
      '- J.Sample, 84532-1234.',
      '— Sam O’Sample.',
    ])
      expect(signed(ending), ending).toEqual([])
    for (const ending of ['Please act now.', 'One Two Three Four Five Six Seven Eight Nine'])
      expect(signed(ending), ending).toHaveLength(1)
  })

  test('hides a name and place added at the very end, in any letter case', () => {
    const endings = [
      'jane doe Springfield, IL',
      'john q. sample springfield il',
      'sincerely pat example',
      'mary placeholder, dayton, ohio.',
      'lee nobody 62701',
      'sam invented, st. louis, mo',
      'Mrs. Pat Example 12 sample lane Exampleton, Lincolnshire ZZ99 9ZZ',
    ]
    const signed = endings.map((ending, i) => record(String(i + 3), `${base} ${ending}`))
    expect(compareWording([record('1', base), record('2', base), ...signed])).toMatchObject({
      differences: [],
      hidden: endings.length,
    })
  })

  test('hides signatures that share a town or surname, or follow a lost period', () => {
    for (const [first, second] of [
      [`${base} jane doe springfield il`, `${base} bob roe springfield il`],
      [`${base} jane doe`, `${base} bob doe`],
      [base, `${base.slice(0, -1)} jane doe springfield`],
    ])
      expect(
        compareWording([record('1', first), record('2', first), record('3', second)]),
        second,
      ).toMatchObject({ differences: [], hidden: 1 })
  })

  test('cuts a signature from the end of a longer edit', () => {
    const edited = `${base.replace('public', 'open to everyone')} jane doe Springfield, IL`
    const result = compareWording([record('1', base), record('2', base), record('3', edited)])
    expect(JSON.stringify(result.differences)).not.toMatch(/jane|Springfield/)
    expect(result.differences[0].added).toContain('open to everyone.')
  })

  test('still lists a word changed in the middle or a sentence added at the end', () => {
    const compare = (text: string) =>
      compareWording([record('1', base), record('2', base), record('3', text)])
    expect(compare(base.replace('keep', 'strongly keep'))).toMatchObject({
      differences: [{ removed: '', added: 'strongly', count: 1 }],
      hidden: 0,
    })
    expect(compare(`${base} Do not do this to me.`).differences).toHaveLength(1)
  })

  test('keeps a change of substance, clips long text and reports a cap', () => {
    const result = compareWording([
      record('1', 'I support the schedule.'),
      record('2', 'I support the schedule.'),
      record('3', `I support the schedule. ${'and more '.repeat(40)}`),
    ])
    expect(result.differences[0].added.length).toBeLessThanOrEqual(161)
    const many = Array.from({ length: maxVariationMembers + 3 }, (_, i) => record(String(i), base))
    expect(compareWording(many)).toMatchObject({ compared: maxVariationMembers, capped: true })
  })

  test('hides addresses, contact details and names wherever they are', () => {
    const shown = (first: string, second: string) =>
      compareWording([record('1', first), record('2', first), record('3', second)])
    for (const ending of [
      'Jane Doe 123 North Main Street Apt 4 Springfield, IL 62704',
      'jane doe 123 north main street apt 4 springfield, il 62704',
      'Sincerely, Jane Doe 123 North Main Street Apt 4 Springfield, IL 62704 (555) 555-0100',
      'Jane Doe, Springfield, IL. Thank you.',
      'Jane Doe. 55 Elm Street. Springfield.',
      'You can reach me at jane@example.org if you have any questions about what I wrote here.',
    ])
      expect(shown(base, `${base} ${ending}`), ending).toMatchObject({ differences: [], hidden: 1 })
    const phone = 'Sent from my iPhone'
    for (const [first, second] of [
      [`${base} Jane Doe ${phone}`, `${base} John Roe ${phone}`],
      [base, `Jane Doe, Springfield IL. ${base}`],
      [base, `I am Jane Doe and I live in the mountains. ${base}`],
      [`${base} Jane Doe wrote this for everyone here.`, `${base} John Roe wrote this for everyone here.`],
    ])
      expect(shown(first, second), second).toMatchObject({ differences: [], hidden: 1 })
    for (const added of ['I hiked 3 times and saw 10000 acres burn.', 'I am a retired nurse.'])
      expect(shown(base, `${base} ${added}`).differences, added).toHaveLength(1)
  })

  test('hides names given in the body of a comment', () => {
    const letter = (name: string, rest = 'I am a student in Ohio.') =>
      `Dear Secretary, My name is ${name}. ${rest} Please keep school meals free for every child.`
    const signed = [record('1', letter('Ann Lee')), record('2', letter('Ann Lee'))]
    for (const text of [
      letter('Bo Diaz'),
      letter('Mr. Bo Diaz'),
      letter('Bo Diaz, RD', 'I am a teacher in Iowa.'),
      letter('Ann Lee').replace('My name is Ann Lee. ', ''),
    ])
      expect(compareWording([...signed, record('3', text)])).toMatchObject({ differences: [], hidden: 1 })
    expect(
      compareWording([...signed, record('3', letter('Ann Lee').replace('every child', 'all'))]).differences,
    ).toHaveLength(1)
  })
})

describe('search highlighting', () => {
  test('matches literally, ignoring case, when folding changes the length', () => {
    expect(matchRanges('Cost (a+b) and (A+B).', '(a+b)')).toEqual([
      [5, 10],
      [15, 20],
    ])
    const text = 'İstanbul and water in İzmir'
    for (const [start, end] of matchRanges(text, 'WATER')) expect(text.slice(start, end)).toBe('water')
    expect(matchRanges(text, 'izmir'.replace('i', 'İ'))).toEqual([[22, 27]])
    expect(highlight('ΟΔΟΣ οδος', 'οδος').filter((part) => part.match)).toHaveLength(2)
    expect(highlight('plain', '  ')).toEqual([{ text: 'plain', match: false }])
  })

  test('marks matches without changing the text of a card', () => {
    const { container } = render(Record, {
      record: record('1', '<b>Water</b> and water.'),
      highlightQuery: 'water',
    })
    expect(container.querySelectorAll('mark')).toHaveLength(2)
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('.original')!.textContent).toBe('<b>Water</b> and water.')
  })
})

describe('comment tools', () => {
  test('copies the shown text with its citation and offers selection when copying fails', async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('denied'))
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    render(Record, {
      record: {
        ...record('SYN-1', 'Keep it public.'),
        posted: '2025-01-02',
        source: 'https://www.regulations.gov/comment/SYN-1',
      },
    })
    const copy = screen.getByRole('button', { name: 'Copy quote with citation' })
    await fireEvent.click(copy)
    expect(writeText).toHaveBeenCalledWith(
      '“Keep it public.”\nPublic comment SYN-1, posted 2025-01-02\nhttps://www.regulations.gov/comment/SYN-1',
    )
    expect(await screen.findByText('Quote copied.')).toBeTruthy()
    await fireEvent.click(copy)
    expect(await screen.findByText('Select and copy this quote.')).toBeTruthy()
    expect(
      (screen.getByRole('textbox', { name: 'Quote with citation' }) as HTMLTextAreaElement).value,
    ).toContain('SYN-1')
  })

  test('picks a readable comment other than the previous one when possible', () => {
    const records = [record('1', 'a'), record('2', 'b'), record('3')]
    expect(pickRandom(records, '1', () => 0)?.id).toBe('2')
    expect(pickRandom(records, '2', () => 0.99)?.id).toBe('1')
    expect(pickRandom([records[0]], '1', () => 0)?.id).toBe('1')
    expect(pickRandom([records[2]])).toBeUndefined()
  })
})
