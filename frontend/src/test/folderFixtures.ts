/** TM-6 L1: one project's folder tree for the vitests, in the order the server answers. */
import type { TestCaseFolder, TestCaseFolderList } from '@/types/test-library'

export const SHOP = '00000000-0000-4000-8000-000000000001'
export const PAYMENTS = '00000000-0000-4000-8000-000000000002'
export const REFUNDS = '00000000-0000-4000-8000-000000000003'
export const SIGN_IN = '00000000-0000-4000-8000-000000000004'

export function folder(id: string, path: string, parent: string | null, cases: number, below = 0): TestCaseFolder {
  const names = path.split('/')
  return {
    id, project_id: 'project-1', parent_id: parent, name: names[names.length - 1], path, depth: names.length, cases, cases_below: below,
  }
}

/** Shop (2) › Payments (3) › Refunds (1), and Sign in (4); 5 test cases are in no folder. */
export const FOLDERS: TestCaseFolderList = {
  project_id: 'project-1',
  items: [
    folder(SHOP, 'Shop', null, 2, 4),
    folder(PAYMENTS, 'Shop/Payments', SHOP, 3, 1),
    folder(REFUNDS, 'Shop/Payments/Refunds', PAYMENTS, 1),
    folder(SIGN_IN, 'Sign in', null, 4),
  ],
  without_folder: 5,
  max_depth: 6,
}

export const NO_FOLDERS_LIST: TestCaseFolderList = { project_id: 'project-1', items: [], without_folder: 8, max_depth: 6 }
