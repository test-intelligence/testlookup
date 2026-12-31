import { describe, expect, it } from 'vitest'
import { cliUploadBlock, cliUploadCommands, serverAddress, shellWord } from './cliUploadCommands'

const WHEEL = 'https://tl.example.com/api/v1/sdk/cli/testlookup_cli-0.4.0-py3-none-any.whl'

describe('cliUploadCommands (issue 987: at most 5 commands from nothing to an uploaded run)', () => {
  it('is three commands when this deployment serves the wheel: install, init, upload', () => {
    const commands = cliUploadCommands({ address: 'https://tl.example.com', projectName: 'Payments', wheelUrl: WHEEL })
    expect(commands.map((c) => c.command)).toEqual([
      `pip install ${WHEEL}`,
      'testlookup init --url https://tl.example.com --project Payments',
      'testlookup upload results.xml',
    ])
    expect(commands.map((c) => c.id)).toEqual(['install', 'init', 'upload'])
  })

  it('is four commands from a clone when the deployment serves no wheel', () => {
    const commands = cliUploadCommands({ address: 'https://tl.example.com', projectName: 'Payments', wheelUrl: null })
    expect(commands.map((c) => c.command)).toEqual([
      'git clone https://github.com/test-intelligence/testlookup.git',
      'pip install ./testlookup/cli',
      'testlookup init --url https://tl.example.com --project Payments',
      'testlookup upload results.xml',
    ])
    expect(commands.length).toBeLessThanOrEqual(5)
  })

  it('leaves --project out when no project is chosen: init lists the projects and asks', () => {
    const [, init] = cliUploadCommands({ address: 'https://tl.example.com', projectName: null, wheelUrl: WHEEL })
    expect(init.command).toBe('testlookup init --url https://tl.example.com')
    expect(cliUploadCommands({ address: 'https://tl.example.com', projectName: '   ', wheelUrl: WHEEL })[1].command)
      .toBe('testlookup init --url https://tl.example.com')
  })

  it('holds no key: neither an option for one nor a value', () => {
    const block = cliUploadBlock(cliUploadCommands({ address: 'https://tl.example.com', projectName: 'Payments', wheelUrl: WHEEL }))
    expect(block).not.toMatch(/api-key|API_KEY|tl_[A-Za-z0-9]/)
    expect(block.split('\n')).toHaveLength(3)
  })

  it('quotes a project name the shell would split or read', () => {
    expect(shellWord('Payments')).toBe('Payments')
    expect(shellWord('Web shop')).toBe('"Web shop"')
    expect(shellWord("Tom's API")).toBe(`"Tom's API"`)
    expect(shellWord('Cost $ave "v2"')).toBe(`'Cost $ave "v2"'`)
    expect(shellWord(`it's $HOME`)).toBe(`'it'\\''s $HOME'`)
    const [, init] = cliUploadCommands({ address: 'https://tl.example.com', projectName: 'Web shop', wheelUrl: WHEEL })
    expect(init.command).toBe('testlookup init --url https://tl.example.com --project "Web shop"')
  })

  it('reads the server address from the API root the browser uses, without the trailing slash', () => {
    expect(serverAddress('https://tl.example.com/')).toBe('https://tl.example.com')
    expect(serverAddress('https://api.example.com:8443/')).toBe('https://api.example.com:8443')
    expect(serverAddress('https://example.com/testlookup/')).toBe('https://example.com/testlookup')
  })
})
