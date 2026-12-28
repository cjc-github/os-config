export type Verb = 'install' | 'update' | 'remove' | 'verify' | 'status'
export type ToolFilter = 'all' | 'selected' | 'installed'
export type MainTab = 'tools' | 'runs'
export type RunTab = 'results' | 'log' | 'history'

export interface ToolItem {
  id: string
  desc?: string
  group?: string
  sudo?: boolean
  type?: string
  action?: string
  artifacts?: string[]
  [key: string]: unknown
}

export interface Profile {
  name: string
  desc?: string
  tools?: string[]
  custom?: boolean
}

export interface ParamField {
  key: string
  label?: string
  type?: string
  options?: Array<string | { label?: string; value?: string }>
  placeholder?: string
  secret?: boolean
  allow_latest?: boolean
  hint?: string
}

export interface ParamGroup {
  id: string
  title?: string
  tools?: string[]
  fields?: ParamField[]
}

export interface PlanItem {
  id: string
  type?: string
  selected: boolean
  required_by?: string[]
  status?: string
  rc?: number
}

export interface PlanData {
  items?: PlanItem[]
  logs?: string[]
  exit?: number
}

export interface LatestVersionInfo {
  key: string
  pkg?: string
  current?: string
  latest: string
  error: string
}

export interface ResultEntry {
  install: string | null
  verify: string | null
}

export interface HistoryRun {
  run_id: string
  verb?: string
  started?: string
  finished?: string
  rc?: number | null
  ok?: number
  skipped?: number
  failed?: number
  pick?: string[]
}

export interface InstalledEntry {
  id: string
  action?: string
  artifacts?: string[]
  ts?: string
}

export interface ToastItem {
  id: number
  message: string
  kind: string
}
