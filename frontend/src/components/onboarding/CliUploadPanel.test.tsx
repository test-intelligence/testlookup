import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { backendUrl } from '@/services/api'

import { useAuthStore } from '@/store/authStore'
import CliUploadPanel from './CliUploadPanel'

const { wheel, copy } = vi.hoisted(() => ({
  wheel: {
    data: undefined as undefined | { available: boolean; version: string | null; filename: string | null; download_url: string | null },
    error: undefined as unknown,
    isLoading: false,
  },
  copy: { fn: (() => Promise.resolve(true)) as (text: string) => Promise<boolean> },
}))

vi.mock('@/hooks/useCliWheel', () => ({ useCliWheel: () => wheel }))
vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: (text: string) => copy.fn(text) }))

// The API's address as this build reaches it: the page's own origin, or the address in VITE_API_BASE_URL
// (CI sets one). `api.backendUrl.test.ts` covers what backendUrl gives for each.
const ORIGIN = backendUrl('/').replace(/\/+$/, '')
const WHEEL_PATH = '/api/v1/sdk/cli/testlookup_cli-0.4.0-py3-none-any.whl'

function serveWheel() {
  wheel.data = { available: true, version: '0.4.0', filename: 'testlookup_cli-0.4.0-py3-none-any.whl', download_url: WHEEL_PATH }
  wheel.error = undefined
  wheel.isLoading = false
}

function renderPanel(projectName?: string | null) {
  return render(
    <MemoryRouter>
      <CliUploadPanel projectName={projectName} />
    </MemoryRouter>,
  )
}

const commandsShown = () => screen.getAllByRole('listitem').map((li) => li.querySelector('code')?.textContent)

describe('CliUploadPanel (issue 987)', () => {
  beforeEach(() => {
    serveWheel()
    copy.fn = vi.fn(() => Promise.resolve(true))
    useAuthStore.setState({ user: { id: 'u-eng', role: 'QA_ENGINEER' } as never })
  })
  afterEach(() => {
    useAuthStore.setState({ user: null })
    vi.useRealTimers()
  })

  it('fills in this deployment\'s address, the project\'s name and the wheel this server serves: three commands', () => {
    renderPanel('Payments')
    expect(screen.getByRole('heading', { name: 'Upload from the CLI' })).toBeInTheDocument()
    expect(commandsShown()).toEqual([
      `pip install ${ORIGIN}${WHEEL_PATH}`,
      `testlookup init --url ${ORIGIN} --project Payments`,
      'testlookup upload results.xml',
    ])
    // Every address in the panel is the one this browser uses for the API: none is built in
    // (a fixed localhost:8000 was, once; CI's own API address is that one, so the name proves nothing).
    const addresses = (screen.getByTestId('cli-upload-panel').textContent ?? '').match(/https?:\/\/[^\s/"']+/g) ?? []
    expect(addresses).toEqual([new URL(ORIGIN).origin, new URL(ORIGIN).origin])
    expect(screen.queryByTestId('cli-upload-from-source')).toBeNull()
    expect(screen.getByTestId('cli-upload-panel')).toHaveTextContent('Python 3.11 or later (this server offers version 0.4.0)')
  })

  it('without the wheel, installs from a clone and says why: four commands', () => {
    wheel.data = { available: false, version: null, filename: null, download_url: null }
    renderPanel('Payments')
    expect(screen.getByTestId('cli-upload-from-source')).toHaveTextContent(
      'This server was built without the CLI package, so the install below is from a clone of the repository.',
    )
    expect(commandsShown()).toEqual([
      'git clone https://github.com/test-intelligence/testlookup.git',
      'pip install ./testlookup/cli',
      `testlookup init --url ${ORIGIN} --project Payments`,
      'testlookup upload results.xml',
    ])
  })

  it('when the download check fails, falls back to the clone and says the server did not answer', () => {
    wheel.data = undefined
    wheel.error = new Error('offline')
    renderPanel('Payments')
    expect(screen.getByTestId('cli-upload-from-source')).toHaveTextContent('This server did not answer the CLI download check')
    expect(commandsShown()[0]).toBe('git clone https://github.com/test-intelligence/testlookup.git')
  })

  it('shows no command it may have to change while the download check is still running', () => {
    wheel.data = undefined
    wheel.isLoading = true
    renderPanel('Payments')
    expect(screen.getByText('Checking which CLI install this server offers…')).toBeInTheDocument()
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('with no project chosen, leaves --project out and says init will ask', () => {
    renderPanel()
    expect(commandsShown()[1]).toBe(`testlookup init --url ${ORIGIN}`)
    expect(screen.getByTestId('cli-upload-panel')).toHaveTextContent('lists your projects and asks which one to save as the default')
  })

  it('creates no key and shows none: it links to My API keys with the sentence to follow', () => {
    renderPanel('Payments')
    const key = screen.getByTestId('cli-upload-key')
    // A QA engineer has no Admin item in the sidebar: the page is reached from My profile.
    expect(within(key).getByRole('link', { name: 'My profile → My API keys' })).toHaveAttribute('href', '/settings/my-api-keys')
    expect(key).toHaveTextContent('create a key there and paste it when testlookup init asks')
    expect(screen.getByTestId('cli-upload-panel').textContent).not.toMatch(/--api-key|API_KEY/)
  })

  it('names the key page as a QA lead sees it: Admin → Account → My API keys', () => {
    useAuthStore.setState({ user: { id: 'u-lead', role: 'QA_LEAD' } as never })
    renderPanel('Payments')
    expect(screen.getByRole('link', { name: 'Admin → Account → My API keys' })).toHaveAttribute('href', '/settings/my-api-keys')
  })

  for (const role of ['VIEWER', 'TESTER']) {
    it(`tells a ${role} who can upload, in place of commands the role cannot run`, () => {
      useAuthStore.setState({ user: { id: 'u-low', role } as never })
      renderPanel('Payments')
      expect(screen.getByTestId('cli-upload-role')).toHaveTextContent('Uploading results needs the QA engineer role or higher')
      expect(screen.queryAllByRole('listitem')).toHaveLength(0)
      expect(screen.queryByTestId('cli-upload-key')).toBeNull()
    })
  }

  it('copies one command and says "Copied"', async () => {
    renderPanel('Payments')
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Copy the command: Connect the CLI to this server' }))
    })
    expect(copy.fn).toHaveBeenCalledWith(`testlookup init --url ${ORIGIN} --project Payments`)
    expect(screen.getByRole('status')).toHaveTextContent('Copied')
  })

  it('copies the whole block, one command per line, and says how many were copied', async () => {
    renderPanel('Payments')
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Copy all 3 commands' }))
    })
    expect(copy.fn).toHaveBeenCalledWith(
      [`pip install ${ORIGIN}${WHEEL_PATH}`, `testlookup init --url ${ORIGIN} --project Payments`, 'testlookup upload results.xml'].join('\n'),
    )
    expect(screen.getByRole('status')).toHaveTextContent('Copied all 3 commands')
  })

  it('says so when the browser refuses the copy', async () => {
    copy.fn = vi.fn(() => Promise.resolve(false))
    renderPanel('Payments')
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Copy all 3 commands' }))
    })
    expect(screen.getByRole('status')).toHaveTextContent('Could not copy. Select the text and copy it by hand.')
  })

  it('From a test runner: one line on the project key, and a link that opens the Connect a test runner guide', () => {
    renderPanel('Payments')
    const runner = screen.getByTestId('cli-upload-runner')
    expect(within(runner).getByRole('heading', { name: 'From a test runner' })).toBeInTheDocument()
    expect(runner).toHaveTextContent('It needs a project key, not a personal key')
    expect(runner).toHaveTextContent('Admin → Project → Streaming API keys')
    expect(within(runner).getByRole('link', { name: /Connect a test runner/ })).toHaveAttribute('href', '/live#connect-a-test-runner')
  })
})
