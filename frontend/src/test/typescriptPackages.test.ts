/**
 * Two TypeScript packages are installed on purpose. `@typescript/native` is
 * TypeScript 7, which type-checks the code and gates the build. The name
 * `typescript` is Microsoft's TypeScript 6 companion, for what imports the
 * compiler API: typescript-eslint, which refuses 6.1 and later, and our own
 * source checks.
 *
 * The companion brings TypeScript 6 with a `tsc` of its own, so
 * `node_modules/.bin/tsc` can be either version: an install that added the
 * companion last linked 6.0.3. The scripts therefore name the compiler's path.
 */
import { describe, expect, it } from 'vitest'

import { readSourceFile } from './readSourceFile'

interface LockedPackage {
  name?: string
  version?: string
}

async function lockedPackages(): Promise<Record<string, LockedPackage>> {
  return JSON.parse(await readSourceFile('package-lock.json')).packages
}

describe('the two TypeScript packages', () => {
  it('locks the TypeScript 6 companion under the name typescript', async () => {
    const companion = (await lockedPackages())['node_modules/typescript']
    expect(companion?.name).toBe('@typescript/typescript6')
  })

  it('runs TypeScript 7 by its path in every script that compiles', async () => {
    const native = (await lockedPackages())['node_modules/@typescript/native']
    expect(native?.name).toBe('typescript')
    expect(native?.version).toMatch(/^7\./)

    const { scripts } = JSON.parse(await readSourceFile('package.json')) as { scripts: Record<string, string> }
    const compiling = Object.entries(scripts).filter(([, command]) => /\btsc\b/.test(command))
    expect(compiling.map(([name]) => name).sort()).toEqual(['build', 'type-check'])
    for (const [name, command] of compiling) {
      expect(command, name).toMatch(/^node node_modules\/@typescript\/native\/bin\/tsc /)
    }
  })
})
