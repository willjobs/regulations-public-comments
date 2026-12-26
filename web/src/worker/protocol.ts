export const protocolVersion = 1

export interface Job {
  version: typeof protocolVersion
  job: string
  dataset: string
  revision: number
}

export type Action =
  | 'resolve'
  | 'freshness'
  | 'validate'
  | 'collect'
  | 'next'
  | 'listHeaders'
  | 'fetchDetails'
  | 'closeCollection'
  | 'load'
  | 'groups'
  | 'semantic'
  | 'topics'
  | 'query'
  | 'stats'
  | 'timeline'
  | 'csv'

export interface Command extends Job {
  action: Action
  runtime: string
  payload: unknown
}

export type Reply = Job & ({ progress: string } | { result: unknown } | { error: string; fatal?: true })
