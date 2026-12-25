import { palette } from './colors'
import type { CommentRecord, Dataset, Message } from './contracts'

const texts = [
  'Please require a 60-day notice before a drinking water rate increase. Households need time to budget, compare assistance options, and ask questions before the new bill arrives.',
  'Please provide water notices in Spanish and Vietnamese and distribute printed copies at libraries. Online-only notices leave some neighbors without timely information.',
  'Small water systems should be allowed to share a reporting portal. Staff in rural districts already file the same information with several agencies.',
  'Our cooperative mails quarterly bills. A 60-day mailing window would help members plan, especially those on fixed incomes.',
  'Translate the notice into the languages residents use. Please keep a phone number for interpretation on the first page.',
  'A shared reporting template would save our two-person utility team time when preparing annual notices.',
  'Publish a phone number in large type and tell readers where to request a paper copy.',
  'Please align the reporting calendar with the state so small systems can submit one annual report.',
  'Rate notices should explain both the dollar change and where households can apply for bill assistance.',
  'We are writing about this proposal and have provided our response separately.',
]

const sizes = [16, 9, 5, 1, 1, 1, 1, 1, 1, 1]
const coordinates = [
  [0.21, 0.24],
  [0.73, 0.32],
  [0.47, 0.78],
  [0.31, 0.38],
  [0.82, 0.43],
  [0.42, 0.65],
  [0.64, 0.22],
  [0.56, 0.87],
  [0.16, 0.45],
  [0.84, 0.78],
] as const
const assignments = [
  'notice',
  'access',
  'reporting',
  'notice',
  'access',
  'reporting',
  'access',
  'reporting',
  'notice',
  undefined,
]

const records: CommentRecord[] = []
const messages: Message[] = sizes.map((size, index) => {
  const members = Array.from({ length: size }, (_, member) => {
    const id = `SAMPLE-${String(records.length + 1).padStart(3, '0')}`
    const day = 1 + (index < 3 ? (member % 6) + index * 4 : (index * 3) % 22)
    records.push({
      id,
      text:
        texts[index] + (index === 0 && member === 5 ? ' A printed budget worksheet would also help.' : ''),
      posted: `2025-04-${String(day).padStart(2, '0')}`,
      received: member % 3 === 0 ? `2025-04-${String(Math.max(1, day - 2)).padStart(2, '0')}` : undefined,
      parent: index % 3 === 2 ? 'SAMPLE-WATER-0002' : 'SAMPLE-WATER-0001',
      organization:
        index === 2 ? 'Sample Rural Water Coalition' : index === 3 ? 'Sample Water Cooperative' : undefined,
      attachmentCount: index === 9 ? 1 : 0,
      attachmentLinks: [],
    })
    return id
  })
  return {
    representative: members[0],
    groupId: size > 1 ? `sample-group-${index + 1}` : undefined,
    members,
    topic: assignments[index],
    point: coordinates[index],
  }
})

records.push(
  {
    id: 'SAMPLE-038',
    posted: '2025-04-09',
    parent: 'SAMPLE-WATER-0001',
    attachmentCount: 2,
    attachmentLinks: [],
  },
  {
    id: 'SAMPLE-039',
    posted: '2025-04-12',
    parent: 'SAMPLE-WATER-0002',
    attachmentCount: 0,
    attachmentLinks: [],
  },
  { id: 'SAMPLE-040', parent: 'SAMPLE-WATER-0002', attachmentLinks: [] },
)

export const example: Dataset = {
  title: 'Drinking water rate notices',
  description:
    'A synthetic snapshot of 40 submissions across two fictional documents. Group assignments, topics, map coordinates, and Smart results are supplied for this preview.',
  origin: 'synthetic',
  snapshot: '2025-04-30',
  projection: 'Illustrative',
  records,
  messages,
  topics: [
    { id: 'notice', keywords: ['rate increases', 'advance notice', 'bill assistance'], color: palette[0] },
    { id: 'access', keywords: ['translations', 'paper notices', 'interpretation'], color: palette[1] },
    { id: 'reporting', keywords: ['small utilities', 'shared reporting', 'staff time'], color: palette[2] },
  ],
  smartQueries: {
    'bill assistance': ['SAMPLE-006', 'SAMPLE-036', 'SAMPLE-031', 'SAMPLE-001'],
    'language access': ['SAMPLE-017', 'SAMPLE-032', 'SAMPLE-034'],
    'small utilities': ['SAMPLE-026', 'SAMPLE-033', 'SAMPLE-035'],
  },
}
