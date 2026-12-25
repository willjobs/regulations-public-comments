import example from './snapshot.json' with { type: 'json' }

/** A fictional sample of three comments with exact totals over 6,452. */
export function fullSnapshot() {
  const fixture = structuredClone(example)
  const [first, second] = fixture.dataset.records.map((record) => record.id)
  const dataset = Object.assign(fixture.dataset, {
    postedCounts: [
      ['2025-04-01', 6000],
      ['2025-04-02', 452],
    ],
    fullAnalysis: {
      comments: 6452,
      analyzed: 6000,
      distinct: 900,
      repeated: 5200,
      groupCount: 40,
      countedOnly: 12,
      attachmentOnly: { submissions: 300 },
      groups: [
        {
          id: 'g1',
          count: 4000,
          share: 0.6667,
          firstPosted: '2025-04-01',
          lastPosted: '2025-04-02',
          representative: { id: first, text: 'Improve access to drinking water.', posted: '2025-04-01' },
          shown: [first, second],
        },
        {
          id: 'g2',
          count: 700,
          representative: {
            sharedWording: true,
            text: `Please keep&nbsp;the creek public.<br/>${'unbroken'.repeat(60)}`,
          },
          shown: [] as string[],
        },
        { id: 'g3', count: 3 },
      ],
      topics: [
        {
          id: 'a',
          keywords: ['water access'],
          submissions: 4500,
          messages: 400,
          examples: [{ id: 'SYN-2025-0001-0900', text: 'A resident&rsquo;s view.<br/>Water matters.' }],
        },
        { id: 'b', keywords: ['reporting'], submissions: 1000, messages: 300 },
      ],
      unassigned: { submissions: 500, messages: 200 },
      source: 'Mirrulations',
      collected: '2025-05-01',
      verified: '2025-05-02',
      failed: 0,
      analysisSettings: { duplicateThreshold: 0.85, topicsFound: 5 },
    },
  })
  Object.assign(dataset.provenance, { recordLimit: 3, sourceTotal: 6452, sampling: 'random' })
  return { schemaVersion: fixture.schemaVersion, dataset }
}
