import type { Dataset, FullAnalysis } from './contracts'

/**
 * Topic and series colors, in a fixed order. Neighbors stay distinguishable with common color vision
 * deficiencies, and every color has at least 3:1 contrast on white.
 */
export const palette = [
  '#9c1f60',
  '#2f6fd0',
  '#c4632f',
  '#8450c8',
  '#5a7a00',
  '#4359c4',
  '#d9661a',
  '#00859c',
  '#b5381c',
  '#1f86c0',
  '#6a3fa8',
  '#0a8a6e',
]

/** Anything without a topic or category of its own. */
export const neutral = '#857a88'

/** A topic of a whole analysis keeps the color of its place in that list, sampled or not. */
export function fullTopicColor(full: FullAnalysis, id: string) {
  const at = full.topics.findIndex((topic) => topic.id === id)
  return at < 0 ? neutral : palette[at % palette.length]
}

/** Published analyses store the colors they were built with, so apply the current ones when opening them. */
export function recolorTopics(dataset: Dataset): Dataset {
  return {
    ...dataset,
    topics: dataset.topics.map((topic, i) => ({
      ...topic,
      color: dataset.fullAnalysis
        ? fullTopicColor(dataset.fullAnalysis, topic.id)
        : palette[i % palette.length],
    })),
  }
}
