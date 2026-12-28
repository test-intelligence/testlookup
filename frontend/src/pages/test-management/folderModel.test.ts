/** TM-6 L1 — the tree the Cases tab shows and the sentences it says. */
import { describe, expect, it } from 'vitest'
import { FOLDERS, PAYMENTS, REFUNDS, SHOP, SIGN_IN, folder } from '@/test/folderFixtures'
import type { FolderSetUpReport, TestCaseFolder } from '@/types/test-library'
import type { ManagedTestCase, TestCaseBulkResponse } from '@/types/test-management'
import {
  above,
  canMoveFolder,
  casesMovingText,
  deleteConsequence,
  emptyFolderText,
  folderById,
  folderFilterText,
  moveTargets,
  movedText,
  nameProblem,
  newFoldersLine,
  parentsOf,
  rowCount,
  setUpDone,
  setUpLine,
  visibleFolders,
  withBelow,
} from './folderModel'
import { EMPTY_CASE_FILTERS } from './caseFilterState'

const items = FOLDERS.items
const [shop, payments, refunds, signIn] = items
const ids = (rows: TestCaseFolder[]) => rows.map((row) => row.id)

describe('the tree', () => {
  it('shows a folder only while every folder above it is open', () => {
    expect(ids(visibleFolders(items, new Set()))).toEqual([SHOP, SIGN_IN])
    expect(ids(visibleFolders(items, new Set([SHOP])))).toEqual([SHOP, PAYMENTS, SIGN_IN])
    expect(ids(visibleFolders(items, new Set([SHOP, PAYMENTS])))).toEqual([SHOP, PAYMENTS, REFUNDS, SIGN_IN])
    expect(ids(visibleFolders(items, new Set([PAYMENTS]))), 'closed above: not shown').toEqual([SHOP, SIGN_IN])
  })

  it('knows what is above and below a folder', () => {
    expect(above(items, REFUNDS)).toEqual([PAYMENTS, SHOP])
    expect(above(items, SHOP)).toEqual([])
    expect(above(items, null)).toEqual([])
    expect([...withBelow(items, SHOP)]).toEqual([SHOP, PAYMENTS, REFUNDS])
    expect([...withBelow(items, SIGN_IN)]).toEqual([SIGN_IN])
    expect([...parentsOf(items)]).toEqual([SHOP, PAYMENTS])
    expect(folderById(items, 'gone')).toBeNull()
  })

  it('counts what choosing a row lists', () => {
    expect(rowCount(shop, true)).toBe(6)
    expect(rowCount(shop, false)).toBe(2)
  })
})

describe('moving a folder', () => {
  it('never into itself, below itself or where it is', () => {
    expect(canMoveFolder(items, shop, shop)).toBe(false)
    expect(canMoveFolder(items, shop, refunds)).toBe(false)
    expect(canMoveFolder(items, payments, shop)).toBe(false)
    expect(canMoveFolder(items, shop, null), 'already at the top').toBe(false)
    expect(canMoveFolder(items, payments, null)).toBe(true)
    expect(canMoveFolder(items, payments, signIn)).toBe(true)
    expect(ids(moveTargets(items, payments))).toEqual([SIGN_IN])
    expect(ids(moveTargets(items, refunds))).toEqual([SHOP, SIGN_IN])
  })

  it('counts the levels below it: six is the most', () => {
    const chain = ['a', 'a/b', 'a/b/c', 'a/b/c/d', 'a/b/c/d/e'].map((path, i, all) => folder(`c${i + 1}`, path, i ? `c${i}` : null, 0, all.length))
    const pair = [folder('p1', 'p', null, 0), folder('p2', 'p/q', 'p1', 0)]
    const all = [...chain, ...pair]
    expect(canMoveFolder(all, pair[0], chain[3]), 'levels 5 and 6').toBe(true)
    expect(canMoveFolder(all, pair[0], chain[4]), 'levels 6 and 7').toBe(false)
    expect(canMoveFolder(all, pair[1], chain[4]), 'one level: 6').toBe(true)
  })
})

describe('what it says', () => {
  it('a name the server would refuse', () => {
    expect(nameProblem('  ')).toBe('Give the folder a name.')
    expect(nameProblem('a/b')).toBe("A folder's name cannot hold a slash (/).")
    expect(nameProblem('x'.repeat(101))).toBe("A folder's name is at most 100 characters.")
    expect(nameProblem(` ${'x'.repeat(100)} `)).toBeNull()
  })

  it('what deleting a folder does', () => {
    expect(deleteConsequence(items, shop)).toBe('The 2 folders in it are deleted too. Its 6 test cases move to no folder.')
    expect(deleteConsequence(items, payments)).toBe('The folder in it is deleted too. Its 4 test cases move to Shop.')
    expect(deleteConsequence(items, refunds)).toBe('Its 1 test case moves to Shop / Payments.')
    expect(deleteConsequence([folder('e', 'Empty', null, 0)], folder('e', 'Empty', null, 0))).toBe('Test cases in it move to no folder.')
  })

  it('what a move did', () => {
    const answer = (over: Partial<TestCaseBulkResponse>): TestCaseBulkResponse =>
      ({ action: 'move_to_folder', requested: 1, changed: 0, unchanged: 0, skipped: 0, not_found: 0, results: [], ...over })
    expect(movedText(answer({ changed: 1 }), payments)).toBe('1 test case moved to Shop / Payments')
    expect(movedText(answer({ changed: 1200, skipped: 1, not_found: 1 }), shop)).toBe('1,200 test cases moved to Shop · 2 skipped')
    expect(movedText(answer({ changed: 2 }), null)).toBe('2 test cases moved out of their folder')
    expect(movedText(answer({ unchanged: 1 }), shop)).toBe('Already in Shop')
    expect(movedText(answer({ unchanged: 1 }), null)).toBe('Already in no folder')
    const refused = answer({ skipped: 1, results: [{ id: 'c', outcome: 'skipped', reason: 'It changed since you read it.' }] })
    expect(movedText(refused, shop)).toBe('It changed since you read it.')
  })

  it('what is dragged, and the filter while the tree is folded away', () => {
    const tc = (title: string) => ({ title }) as ManagedTestCase
    expect(casesMovingText([tc('Pay by card')])).toBe('Pay by card')
    expect(casesMovingText([tc('a'), tc('b')])).toBe('2 test cases')
    expect(folderFilterText(items, PAYMENTS, true)).toBe('Folder: Shop / Payments')
    expect(folderFilterText(items, PAYMENTS, false)).toBe('Folder: Shop / Payments, without subfolders')
    expect(folderFilterText(items, 'none', true)).toBe('No folder')
  })

  it('an empty list, when a folder is all that filters it', () => {
    const only = (folder: string | null, over = {}) => emptyFolderText(items, { ...EMPTY_CASE_FILTERS, folder, ...over }, true)
    expect(only(PAYMENTS)).toEqual({ title: 'No test cases in Payments.', hint: 'Drag test cases onto the folder, or select them and choose Move to folder.' })
    expect(only(PAYMENTS, { subfolders: false })?.title).toBe('No test cases in Payments.')
    expect(emptyFolderText(items, { ...EMPTY_CASE_FILTERS, folder: PAYMENTS }, false)?.hint).toBeNull()
    expect(only('none')).toEqual({ title: 'Every test case is in a folder.', hint: null })
    // Another filter can be the reason, so the list says what it said before.
    expect([only(PAYMENTS, { priorities: ['high'] }), only(null), only('gone')]).toEqual([null, null, null])
  })

  it('the first folders: before and after', () => {
    const report = (over: Partial<FolderSetUpReport>): FolderSetUpReport =>
      ({ project_id: 'p', source: 'suite', dry_run: true, folders: [], folders_new: 0, cases: 0, without_value: 0, left_out: [], ...over })
    expect(setUpLine(report({ folders_new: 6, cases: 42, without_value: 3 })))
      .toBe('6 folders will be created and 42 test cases moved into folders. 3 test cases have no suite and stay in no folder.')
    expect(setUpLine(report({ folders_new: 1, cases: 1, without_value: 1, source: 'feature_area' })))
      .toBe('1 folder will be created and 1 test case moved into folders. 1 test case has no feature area and stays in no folder.')
    expect(setUpLine(report({}))).toBe('No test case outside a folder has a suite, so there is nothing to create.')
    expect(setUpDone(report({ folders_new: 6, cases: 42 }))).toBe('6 folders created, 42 test cases moved')
  })

  it("an import's new folders, the first ten of them", () => {
    expect(newFoldersLine(undefined, false)).toBeNull()
    expect(newFoldersLine([], false)).toBeNull()
    expect(newFoldersLine(['Shop', 'Shop/Payments'], false)).toBe('2 new folders: Shop, Shop / Payments')
    expect(newFoldersLine(['Shop'], true)).toBe('1 new folder created: Shop')
    expect(newFoldersLine(Array.from({ length: 12 }, (_, i) => `F${i}`), false)).toMatch(/^12 new folders: F0, .*F9 and 2 more$/)
  })
})
