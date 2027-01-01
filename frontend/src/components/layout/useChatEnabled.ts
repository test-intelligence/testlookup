import { isLLMAvailable, useAIConfig } from '@/hooks/useAIConfig'
import { useFeatureEnabled } from '@/hooks/useFeatureFlags'

/**
 * Whether the Ask AI chat can run here (US-2.1): its flag is on and the
 * analysis mode calls a model (LLM or Auto; the page and the server refuse it
 * in ML mode too). The sidebar and the section tabs both ask, so the entry and
 * its tabs agree (issue 991).
 */
export function useChatEnabled(): boolean {
  const { data: aiConfig } = useAIConfig()
  return useFeatureEnabled('ask_ai_chat') && !!aiConfig && isLLMAvailable(aiConfig)
}
