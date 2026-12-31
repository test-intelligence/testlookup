/**
 * The commands of the "Upload from the CLI" panel (issue 987): from nothing to
 * an uploaded run in three commands when this deployment serves the CLI wheel,
 * four from a clone of the repository. Pure, so the exact text is tested
 * without rendering.
 *
 * No command holds a key: `testlookup init` asks for it (hidden) and checks it
 * against the server before it saves anything.
 */

/** The clone the from-source install starts from (`cli/README.md`, "From source"). */
export const CLI_REPOSITORY_URL = 'https://github.com/test-intelligence/testlookup.git'

/** The report in the upload command: the reader replaces it with their own file or directory. */
export const SAMPLE_REPORT_PATH = 'results.xml'

/** The panel's anchor: `/getting-started#upload-from-the-cli` (the Home first-run card links here). */
export const CLI_UPLOAD_PANEL_ID = 'upload-from-the-cli'

/** The id of the Live page's "Connect a test runner" guide, and the link that opens it. */
export const CONNECT_RUNNER_ID = 'connect-a-test-runner'
export const CONNECT_RUNNER_LINK = `/live#${CONNECT_RUNNER_ID}`

export type CliCommandId = 'install' | 'clone' | 'init' | 'upload'

export interface CliCommand {
  id: CliCommandId
  /** What the command does, shown above it. */
  label: string
  command: string
}

/**
 * The address the CLI takes as `--url`: the address this browser already uses
 * for the API (`backendUrl('/')` in `services/api.ts`), without its trailing
 * slash. On a default install the web address proxies `/api`, so this is the
 * address in the address bar.
 */
export function serverAddress(apiRootUrl: string): string {
  return apiRootUrl.replace(/\/+$/, '')
}

/**
 * One shell word for `value`. A plain name is left as it is; a name with
 * spaces goes in double quotes (they work in sh, PowerShell and cmd); a name
 * with a character the shell would read inside double quotes goes in single
 * quotes.
 */
export function shellWord(value: string): string {
  if (/^[A-Za-z0-9._\-/:]+$/.test(value)) return value
  if (!/["$`\\!]/.test(value)) return `"${value}"`
  return `'${value.replace(/'/g, `'\\''`)}'`
}

export interface CliUploadInput {
  /** This deployment's API address ({@link serverAddress}). */
  address: string
  /** The selected project's name; without one `init` lists the projects and asks. */
  projectName?: string | null
  /** The absolute address of the CLI wheel this deployment serves; `null` when it serves none. */
  wheelUrl?: string | null
}

/** The commands, in the order they are run. */
export function cliUploadCommands({ address, projectName, wheelUrl }: CliUploadInput): CliCommand[] {
  const install: CliCommand[] = wheelUrl
    ? [{ id: 'install', label: 'Install the CLI from this server', command: `pip install ${wheelUrl}` }]
    : [
        { id: 'clone', label: 'Get the source', command: `git clone ${CLI_REPOSITORY_URL}` },
        { id: 'install', label: 'Install the CLI from the clone', command: 'pip install ./testlookup/cli' },
      ]
  const name = projectName?.trim()
  const init = `testlookup init --url ${shellWord(address)}` + (name ? ` --project ${shellWord(name)}` : '')
  return [
    ...install,
    { id: 'init', label: 'Connect the CLI to this server', command: init },
    { id: 'upload', label: 'Upload a report', command: `testlookup upload ${SAMPLE_REPORT_PATH}` },
  ]
}

/** The whole block, one command per line, as the "Copy all" button copies it. */
export function cliUploadBlock(commands: readonly CliCommand[]): string {
  return commands.map((c) => c.command).join('\n')
}
