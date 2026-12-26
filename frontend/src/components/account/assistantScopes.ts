/** What a connected assistant may do, in the words the consent page and the profile list both use. */
export const SCOPE_TEXT: Record<string, string> = {
  'project:read': "Read this project's data",
  'project:write': 'Triage and write below the QA-lead role',
  ai: 'Ask questions and start AI runs',
}

export const scopeText = (scope: string): string => SCOPE_TEXT[scope] ?? scope
