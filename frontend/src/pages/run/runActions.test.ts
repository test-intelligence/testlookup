/**
 * W23c (§3.4): the run page's PDF and evidence bundle say WHY a download was refused, once.
 *
 * Once the review gate is enforced, both answer an unreviewed report with a 409 whose body is
 * `{detail: {code: "report_pending_review", message}}`, sent as a file because the request asks for one. Through the
 * real services and the real request layer: only the network and the toast are stand-ins.
 */
import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import toast from 'react-hot-toast'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/services/api'
import { downloadRunEvidenceBundle, downloadRunPdf } from './runActions'

vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }))

const PENDING_MESSAGE =
  'This AI-generated report has not been accepted by a human reviewer, so it cannot be distributed.'

const asked: string[] = []
/** The answer to every request: a refusal with this body, or no answer at all. */
const refuse = (body?: BlobPart) => {
  api.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    // The path alone: CI sets VITE_API_URL, which puts a host in front of it.
    const { pathname, search } = new URL(api.getUri(config), 'http://localhost')
    asked.push(pathname + search)
    if (body === undefined) throw new AxiosError('Network Error', 'ERR_NETWORK', config)
    const response = { status: 409, data: new Blob([body]), headers: {}, config } as AxiosResponse
    throw new AxiosError('Request failed with status code 409', 'ERR_BAD_REQUEST', config, {}, response)
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  asked.length = 0
})
afterEach(() => { api.defaults.adapter = undefined })

describe.each([
  ['PDF', downloadRunPdf, '/api/v1/reports/runs/run-1/pdf?layout=executive', 'PDF export failed'],
  ['evidence bundle', downloadRunEvidenceBundle, '/api/v1/reports/runs/run-1/evidence-bundle', 'Bundle export failed'],
])('a refused %s', (_name, download, address, words) => {
  it('says the server\'s sentence once', async () => {
    refuse(JSON.stringify({ detail: { code: 'report_pending_review', message: PENDING_MESSAGE } }))
    await download('run-1')
    expect(asked).toEqual([address])
    expect(vi.mocked(toast.error).mock.calls).toEqual([[PENDING_MESSAGE]])
  })

  it.each([
    ['nobody answered', undefined],
    ['a gateway answered with a page of its own', '<html>bad gateway</html>'],
  ])('says so in plain words, once, when %s', async (_why, body) => {
    refuse(body)
    await download('run-1')
    expect(vi.mocked(toast.error).mock.calls).toEqual([[words]])
  })
})
