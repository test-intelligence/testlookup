export const listUrl = '/test-management?tab=pull-requests'
export const reviewUrl = (batch: string) => `${listUrl}&prBatch=${encodeURIComponent(batch)}`
