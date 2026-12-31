/**
 * Saving AI Configuration: each control changes its own value and nothing else
 * of what the server gave, a typed key is sent only when there is one, and a
 * refusal is said. The real hooks run over mocked services.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { appSettingsService } from '@/services/appSettingsService'
import { useAuthStore } from '@/store/authStore'
import AIConfigPage from './AIConfigPage'

vi.mock('@/services/appSettingsService', () => ({
  appSettingsService: { getAIConfig: vi.fn(), updateAIConfig: vi.fn(), getAIModelStatus: vi.fn(), getMLStatus: vi.fn(), retrainML: vi.fn() },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
// These two cards have their own tests.
vi.mock('@/components/settings/MLTrainingCard', () => ({ default: () => null }))
vi.mock('@/components/settings/EmbeddingIndexStatus', () => ({ default: () => null }))

const service = vi.mocked(appSettingsService)
const initialAuth = useAuthStore.getState()
/** What the form holds, and so what Save sends when nothing is touched. */
const FORM = {
  llm_provider: 'ollama', llm_model: 'qwen2.5:7b', llm_temperature: 0.1, llm_max_tokens: 4096, ai_offline_mode: true,
  embedding_provider: 'ollama', embedding_model: 'nomic-embed-text', ai_confidence_threshold: 80, ai_timeout_seconds: 300,
  deep_investigation_enabled: true, finetune_enabled: true, analysis_mode: 'auto', knowledge_rag_enabled: false, rag_faithfulness_evaluator: 'ollama',
}
const CHAIN = [{ mode: 'ml', available: false, reason: null }, { mode: 'llm', available: false, reason: null }, { mode: 'rules', available: true, reason: null }]
const STATUS = {
  ollama_reachable: true, ollama_error: null, ollama_base_url: null, installed_models: [], required: [], fallback_chain: CHAIN,
  offline_mode: true, llm_provider: 'ollama', analysis_mode: 'auto',
}

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me', role: 'ADMIN' } as never })
  service.getAIConfig.mockResolvedValue({ ...FORM, openai_key_set: true } as never)
  service.updateAIConfig.mockImplementation(async (sent) => ({ ...FORM, ...sent }) as never)
  service.getAIModelStatus.mockResolvedValue(STATUS as never)
  service.getMLStatus.mockResolvedValue({ model_available: false, training: { state: 'idle' } } as never)
})
afterEach(() => { useAuthStore.setState(initialAuth) })

const show = async (ready = 'Cloud API Keys') => {
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter><AIConfigPage /></MemoryRouter></SWRConfig>)
  await screen.findByText(ready)
}
/** “Provider” and “Model” are asked twice; the language model's come first. */
const field = (label: string | RegExp) => screen.getAllByLabelText(label)[0] as HTMLInputElement
const set = (label: string | RegExp, value: string | null) => (value === null ? fireEvent.click(field(label)) : fireEvent.change(field(label), { target: { value } }))
const save = async () => {
  fireEvent.click(screen.getByRole('button', { name: /Save Configuration/ }))
  await waitFor(() => expect(screen.getByRole('button', { name: /Save Configuration/ })).toBeEnabled())
}

describe('Save', () => {
  it.each<[string, string | RegExp, string | null, object]>([
    ['the engine', /^Machine Learning/, null, { analysis_mode: 'ml' }],
    ['the provider', 'Provider', 'anthropic', { llm_provider: 'anthropic' }],
    ['the model', 'Model', 'llama3', { llm_model: 'llama3' }],
    ['the temperature', /^Temperature/, '0.7', { llm_temperature: 0.7 }],
    ['the token limit', 'Max Tokens', '8192', { llm_max_tokens: 8192 }],
    ['the confidence threshold', /^Confidence threshold \(%\)/, '65', { ai_confidence_threshold: 65 }],
    ['offline mode', 'Offline', null, { ai_offline_mode: false }],
    ['Knowledge RAG', /^Enable Knowledge RAG/, null, { knowledge_rag_enabled: true }],
    ['an OpenAI key', /^OpenAI API Key/, 'typed-1', { openai_api_key: 'typed-1' }],
    ['a Google key', /^Google API Key/, 'typed-2', { google_api_key: 'typed-2' }],
    ['an Anthropic key', /^Anthropic API Key/, 'typed-3', { anthropic_api_key: 'typed-3' }],
    ['an OpenRouter key', /^OpenRouter API Key/, 'typed-4', { openrouter_api_key: 'typed-4' }],
  ])('sends %s, and everything else as it was', async (_what, label, value, changed) => {
    await show()
    set(label, value)
    await save()
    expect(service.updateAIConfig).toHaveBeenCalledWith({ ...FORM, ...changed }, undefined)
    expect(toast.success).toHaveBeenCalledWith('AI configuration saved')
  })

  it('leaves the stored key alone when a typed one is taken back', async () => {
    await show()
    expect(field(/^OpenAI API Key/)).toHaveAttribute('placeholder', '••••••••')
    set(/^OpenAI API Key/, 'typed')
    set(/^OpenAI API Key/, '')
    await save()
    expect(service.updateAIConfig.mock.calls[0][0].openai_api_key).toBeUndefined()
  })

  it('refused says so and keeps the choice', async () => {
    service.updateAIConfig.mockRejectedValue(new Error('no'))
    await show()
    set('Model', 'llama3')
    await save()
    expect(toast.error).toHaveBeenCalledWith('Failed to save AI configuration')
    expect(field('Model')).toHaveValue('llama3')
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('of another embedder, refused for a reason that is not about it, gives the server’s words', async () => {
    service.updateAIConfig.mockRejectedValue({ response: { status: 409, data: { detail: 'Another change is being saved' } } })
    await show()
    fireEvent.change(screen.getAllByLabelText('Model')[1], { target: { value: 'bge-m3' } })
    await save()
    expect(toast.error).toHaveBeenCalledWith('Failed to save AI configuration: Another change is being saved')
  })

  // The server ignores a null: an emptied number would leave the old one in force.
  it('does not call an emptied number saved', async () => {
    await show()
    set('Max Tokens', '')
    await save()
    expect({ said: vi.mocked(toast.success).mock.calls.length, box: field('Max Tokens').value }).not.toEqual({ said: 1, box: '' })
  })

  it.each<[string | RegExp, string, object]>([
    [/^Temperature/, '0.7', { llm_temperature: 0.7 }],
    ['Max Tokens', '8192', { llm_max_tokens: 8192 }],
    [/^Confidence threshold \(%\)/, '65', { ai_confidence_threshold: 65 }],
    [/^Timeout/, '120', { ai_timeout_seconds: 120 }],
  ])('sends nothing while %s is empty, and the number typed next', async (label, next, changed) => {
    await show()
    set(label, '')
    await save()
    expect(field(label)).toBeInvalid()
    expect(service.updateAIConfig).not.toHaveBeenCalled()
    set(label, next)
    await save()
    expect(service.updateAIConfig).toHaveBeenCalledWith({ ...FORM, ...changed }, undefined)
  })
})

it('a configuration that cannot be read says so and offers no form', async () => {
  service.getAIConfig.mockRejectedValue(new Error('no'))
  await show('Could not load AI configuration')
  expect(screen.queryByRole('button', { name: /Save Configuration/ })).not.toBeInTheDocument()
})

it('a QA lead reads the settings and can change none', async () => {
  useAuthStore.setState({ user: { id: 'me', role: 'QA_LEAD' } as never })
  await show()
  for (const control of [...screen.getAllByRole('radio'), ...screen.getAllByRole('combobox'), ...screen.getAllByRole('checkbox'), field(/^OpenAI API Key/)]) expect(control).toBeDisabled()
  expect(screen.queryByRole('button', { name: /Save Configuration/ })).not.toBeInTheDocument()
})

it.each([[false, 'Unreachable'], [true, 'Model Missing']])('an older server that gives no reason: Ollama answering %s reads “%s”', async (reachable, badge) => {
  service.getAIModelStatus.mockResolvedValue({ ...STATUS, ollama_reachable: reachable } as never)
  await show()
  expect(await screen.findByText(badge)).toBeInTheDocument()
})
