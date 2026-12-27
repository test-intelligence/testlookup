import { deleteData, getData, putData } from './http'

export type Edition = 'bitbucket_dc' | 'bitbucket_cloud'
export interface Connection {
  id: string
  repository: string
  api_base: string
  comment_author: string | null
}
type Update = Omit<Connection, 'id'> & { expected_id: string | null; token: string }

const path = (project: string, edition: Edition) => `/api/v1/projects/${project}/bitbucket/${edition}`
const quiet = { suppressToast: true }
export const bitbucketService = {
  get: (project: string, edition: Edition) => getData<Connection | null>(path(project, edition), quiet),
  save: (project: string, edition: Edition, update: Update) => putData<Connection>(path(project, edition), update, quiet),
  disconnect: (project: string, edition: Edition, expected_id: string) =>
    deleteData(path(project, edition), { ...quiet, params: { expected_id } }),
}
