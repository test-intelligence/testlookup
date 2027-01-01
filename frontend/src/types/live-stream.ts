export interface LiveSessionCreate {
  project_id: string
  run_id?: string
  client_name: string
  machine_id?: string
  build_number?: string
  framework?: string
  branch?: string
  commit_hash?: string
  total_tests?: number
  release_name?: string
  launch_name?: string
  suite_name?: string
  metadata?: Record<string, unknown>
}

export interface LiveSessionResponse {
  session_id: string
  session_token: string
  run_id: string
  project_id: string
  expires_in: number
  created_at: string
}

export interface LiveSessionState {
  run_id: string
  /** Canonical TestRun.id this session resolves to. Use this — not `run_id`
   *  — when constructing /runs/<id> links: SDKs frequently emit non-UUID
   *  slugs (e.g. `local-abc12345`) and the backend stores the TestRun under
   *  `uuid5(NAMESPACE_DNS, run_id)`. The legacy `run_id` field is preserved
   *  for display and for deduping by build identity. */
  test_run_id?: string | null
  project_id: string
  build_number: string
  status: string
  total: number
  /** Runner estimate, separate from the distinct results received so far. */
  planned_tests?: number | null
  passed: number
  failed: number
  skipped: number
  broken: number
  unknown?: number
  /** None until a test has passed or failed (it was sent as 0). */
  pass_rate: number | null
  current_test?: string
  started_at?: string
  last_event_at?: string
  client_name?: string
  completed_at?: string
  release_name?: string
  launch_name?: string
  suite_name?: string | null
  /** Per-(project, primary_suite_name) run number, 1-based, computed
   *  server-side via ROW_NUMBER(). The /live UI shows ``Run #N`` instead
   *  of the SDK build_number so the same run is recognisable across pages. */
  run_seq?: number | null
}

export interface ActiveSessionsResponse {
  sessions: LiveSessionState[]
  count: number
}

export interface SessionDetail extends LiveSessionState {
  session_id: string
  client_name: string
  machine_id?: string
  framework?: string
  branch?: string
  events_received: number
  completed_at?: string
}
