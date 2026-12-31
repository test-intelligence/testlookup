import { fileURLToPath } from 'node:url'
import { createServer, type ViteDevServer } from 'vite'

// Own the server instead of relying on shell/taskkill process-tree teardown.
// The required regression lane inherits this setup too.
export default async function setup() {
  let server: ViteDevServer | undefined
  let expired = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const startup = async () => {
    server = await createServer({
      root: fileURLToPath(new URL('../', import.meta.url)),
      configFile: fileURLToPath(new URL('../vite.config.ts', import.meta.url)),
      server: { host: '127.0.0.1', port: 4179, strictPort: true },
      clearScreen: false,
    })
    if (expired) { await server.close(); return }
    await server.listen()
  }
  try {
    await Promise.race([
      startup(),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => { expired = true; reject(new Error('Vite startup exceeded 120 seconds')) }, 120_000)
      }),
    ])
  } catch (error) {
    await server?.close()
    throw error
  } finally {
    clearTimeout(timer)
  }
  return async () => { await server?.close() }
}
