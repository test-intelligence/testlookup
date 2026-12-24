/**
 * Each setting of an agent's configuration, alone: it is sent with the version
 * the form was read at, the rest of the document untouched, and the form then
 * shows the saved version. The real hook runs over a small in-memory server.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { refreshAgentGovernance } from '@/hooks/useAgentGovernance'
import { agentGovernanceService } from '@/services/agentGovernanceService'
import type { AgentConfigDocument, AgentConfigView } from '@/types/agentConfig'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import AgentConfigPanel from './AgentConfigPanel'

vi.mock('@/services/agentGovernanceService', () => ({ agentGovernanceService: { listAgentConfigs: vi.fn(), updateAgentConfig: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const service = vi.mocked(agentGovernanceService)
const AGENT = 'agent.summary.v1'
const DOC = {
  agent_id: AGENT, enabled: true, mode: 'shadow', model: { tier: 'auto' }, retry: { max_attempts: 5 }, timeout_seconds: 60,
  tools: { allowlist: [] }, budget: { max_llm_calls_per_run: 30, max_tokens_per_run: 60_000, max_cost_usd_per_run: 5, max_runs_per_day: 10 },
  review: { policy: 'human_required', auto_reviewer: false, second_model_check: false },
  override_policy: { allow_tier_downgrade: true, allow_retry_decrease: true, allow_tool_narrowing: true },
} as unknown as AgentConfigDocument
const view = (config: AgentConfigDocument, config_version = 1): AgentConfigView => ({
  agent_id: AGENT, source: 'project', config_version, valid: true, errors: [], updated_at: null, updated_by: null, config,
})
/** Each project's configuration as the server holds it. */
let stored: Record<string, AgentConfigView[]>

beforeEach(() => {
  vi.resetAllMocks()
  stored = { p1: [view(DOC)], p2: [view({ ...DOC, mode: 'suggest' })] }
  service.listAgentConfigs.mockImplementation(async (project) => ({ configs: stored[project], tools: {} }) as never)
  service.updateAgentConfig.mockImplementation(async (project, _agent, config, version) => { stored = { ...stored, [project]: [view(config, version + 1)] }; return stored[project][0] })
})
afterEach(() => resetAppMutate())

const cache = () => { const map = new Map(); return () => map }
const show = async () => {
  const value = { provider: cache(), dedupingInterval: 0, shouldRetryOnError: false }
  const ui = (project: string) => <SWRConfig value={value}><SwrMutateBridge /><AgentConfigPanel projectId={project} /></SWRConfig>
  const page = render(ui('p1'))
  await screen.findByRole('tabpanel')
  return { go: (project: string) => page.rerender(ui(project)) }
}
const save = () => screen.getByRole('button', { name: 'Save configuration' })
const box = (label: string) => screen.getByLabelText(label)

it.each<[string, number | null, (d: AgentConfigDocument) => Partial<AgentConfigDocument>]>([
  ['Enabled', null, () => ({ enabled: false })],
  ['Max runs / day', 0, (d) => ({ budget: { ...d.budget, max_runs_per_day: 0 } })],
  ['Max LLM calls / run', 3, (d) => ({ budget: { ...d.budget, max_llm_calls_per_run: 3 } })],
  ['Max tokens / run', 900, (d) => ({ budget: { ...d.budget, max_tokens_per_run: 900 } })],
  ['Timeout (seconds)', 90, () => ({ timeout_seconds: 90 })],
  ['Automatic reviewer', null, (d) => ({ review: { ...d.review, auto_reviewer: true } })],
  ['Second-model check', null, (d) => ({ review: { ...d.review, second_model_check: true } })],
  ['Lower the model tier', null, (d) => ({ override_policy: { ...d.override_policy, allow_tier_downgrade: false } })],
  ['Lower max attempts', null, (d) => ({ override_policy: { ...d.override_policy, allow_retry_decrease: false } })],
  ['Narrow the tool allowlist', null, (d) => ({ override_policy: { ...d.override_policy, allow_tool_narrowing: false } })],
])('“%s” is saved alone, and the form shows the new version', async (label, value, changed) => {
  await show()
  if (value === null) fireEvent.click(box(label))
  else fireEvent.change(box(label), { target: { value: String(value) } })
  fireEvent.click(save())
  await waitFor(() => expect(screen.getByText(/^Version/)).toHaveTextContent('Version 2'))
  expect(service.updateAgentConfig).toHaveBeenCalledWith('p1', AGENT, { ...DOC, ...changed(DOC) }, 1)
  if (value === null) expect((box(label) as HTMLInputElement).checked).toBe(!['Enabled', 'Lower the model tier', 'Lower max attempts', 'Narrow the tool allowlist'].includes(label))
  else expect(box(label)).toHaveValue(value)
  expect(save()).toBeDisabled()
})

it('takes over a version saved from the policy cards above, so the next save is not made on the old one', async () => {
  await show()
  stored.p1 = [view({ ...DOC, mode: 'suggest' }, 2)]
  await act(async () => { await refreshAgentGovernance('p1') })
  await waitFor(() => expect(screen.getByText(/^Version/)).toHaveTextContent('Version 2'))
  expect(screen.getByRole('radio', { name: 'Suggest' })).toBeChecked()
  expect(save()).toBeDisabled()
})

it('an emptied number is not zero: it cannot be saved, and no worst case is worked out from it', async () => {
  await show()
  fireEvent.change(box('Max attempts'), { target: { value: '' } })
  expect(box('Max attempts')).toBeInvalid()
  expect(screen.getByTestId('worst-case')).toHaveTextContent('Worst case —')
  expect(save()).toBeDisabled()
})

describe('the project', () => {
  it('with no agents says so', async () => {
    const { go } = await show()
    stored.p3 = []
    go('p3')
    expect(await screen.findByText('No configurable agents are registered.')).toBeInTheDocument()
  })

  // BUG: AgentConfigPanel.tsx:445 keys the form on the agent and the version, not the project. Between two projects read
  // before, whose configurations carry the same version, the form keeps the first one's document: it is shown as the
  // second project's, and "Save configuration" is ready to write it there.
  it.fails('switched to is the one the form shows, also when both were read before', async () => {
    const { go } = await show()
    go('p2')
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Suggest' })).toBeChecked())
    go('p1')
    await waitFor(() => expect(service.listAgentConfigs).toHaveBeenCalledTimes(3))
    expect(screen.getByRole('radio', { name: 'Shadow' })).toBeChecked()
  })
})
