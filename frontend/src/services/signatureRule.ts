import { useProjectStore } from '@/store/projectStore'

/** The refusal that says this project requires an electronic signature (TM-4 A5). */
export function asksForSignature(error: unknown): boolean {
  const refusal = (error as { response?: { data?: { detail?: { code?: unknown } | null } } } | null)?.response
  const detail = refusal?.data?.detail
  return !!detail && typeof detail === 'object' && detail.code === 'signature_required'
}

/**
 * The setting can be switched on while a page is open. The refusal says so, the
 * projects are read again, and the form that was refused asks for the signature.
 */
export async function learnsSignatureRule<T>(sent: Promise<T>): Promise<T> {
  try {
    return await sent
  } catch (error) {
    if (asksForSignature(error)) await useProjectStore.getState().refreshProjects().catch(() => undefined)
    throw error
  }
}
