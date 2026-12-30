/**
 * TM-6 L1 — the folder tree of the Cases tab: what it shows and what it says.
 * Pure: no React, no request.
 *
 * The server lists every folder with its path, a parent before what is in it,
 * so the tree is that list with the folders under a closed one left out. A
 * path is shown with spaces around the slashes (`Shop / Payments`); the server
 * takes and writes it without them.
 */
import type { FolderSetUpReport, FolderSetUpSource, TestCaseFolder } from '@/types/test-library'
import type { ManagedTestCase, TestCaseBulkResponse } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import { hasCaseFilters, type CaseFilterState } from './caseFilterState'

/** The folder filter's word for the cases in no folder (= the server's `NO_FOLDER`). */
export const NO_FOLDER = 'none'
/** = the server's `MAX_DEPTH` and `NAME_MAX`. */
export const FOLDER_MAX_DEPTH = 6
export const FOLDER_NAME_MAX = 100

export const FOLDERS_TITLE = 'Folders'
export const ALL_CASES_LABEL = 'All test cases'
export const NO_FOLDER_LABEL = 'No folder'
export const TOP_LABEL = 'Top level'
export const NO_FOLDERS_TEXT = 'No folders yet. A folder groups test cases; a case in a folder keeps its suite.'
export const SUBFOLDERS_LABEL = 'Include subfolders'
export const FOLDERS_FAILED = 'The folders could not be loaded.'
export const FOLDER_SAVE_FAILED = 'The folder could not be saved. Try again.'
export const FOLDER_DELETE_FAILED = 'The folder could not be deleted. Try again.'
export const MOVE_FAILED = 'The test cases could not be moved. Try again.'

const plural = (n: number, one: string, many = `${one}s`): string => `${formatNumber(n)} ${n === 1 ? one : many}`

export function shownPath(path: string): string {
  return path.split('/').join(' / ')
}

/** The folder with this id, or null (gone, or another project's). */
export function folderById(folders: readonly TestCaseFolder[], id: string | null | undefined): TestCaseFolder | null {
  return id ? folders.find((folder) => folder.id === id) ?? null : null
}

export function parentsOf(folders: readonly TestCaseFolder[]): Set<string> {
  return new Set(folders.flatMap((folder) => (folder.parent_id ? [folder.parent_id] : [])))
}

/** The ids of the folders above this one. */
export function above(folders: readonly TestCaseFolder[], id: string | null | undefined): string[] {
  const ids: string[] = []
  let at = folderById(folders, id)
  while (at?.parent_id && !ids.includes(at.parent_id)) {
    ids.push(at.parent_id)
    at = folderById(folders, at.parent_id)
  }
  return ids
}

/** This folder and every one below it. */
export function withBelow(folders: readonly TestCaseFolder[], id: string): Set<string> {
  const found = new Set([id])
  // A parent comes before what is in it, so one pass finds every level.
  for (const folder of folders) if (folder.parent_id && found.has(folder.parent_id)) found.add(folder.id)
  return found
}

/** The rows the tree shows: a folder whose every folder above is open. */
export function visibleFolders(folders: readonly TestCaseFolder[], open: ReadonlySet<string>): TestCaseFolder[] {
  const shown = new Set<string>()
  return folders.filter((folder) => {
    const visible = !folder.parent_id || (shown.has(folder.parent_id) && open.has(folder.parent_id))
    if (visible) shown.add(folder.id)
    return visible
  })
}

/** What a row counts: what choosing it lists. */
export function rowCount(folder: TestCaseFolder, subfolders: boolean): number {
  return subfolders ? folder.cases + folder.cases_below : folder.cases
}

/** How many levels this folder and what is below it take. */
function levelsOf(folders: readonly TestCaseFolder[], folder: TestCaseFolder): number {
  const inside = withBelow(folders, folder.id)
  return Math.max(...folders.filter((one) => inside.has(one.id)).map((one) => one.depth)) - folder.depth + 1
}

/** Whether `folder` can be put in `parent` (null = the top): not where it is, not in itself, not too deep. */
export function canMoveFolder(folders: readonly TestCaseFolder[], folder: TestCaseFolder, parent: TestCaseFolder | null): boolean {
  if ((folder.parent_id ?? null) === (parent?.id ?? null)) return false
  if (!parent) return true
  return !withBelow(folders, folder.id).has(parent.id) && parent.depth + levelsOf(folders, folder) <= FOLDER_MAX_DEPTH
}

/** The folders another one can be added in, or moved to. */
export function moveTargets(folders: readonly TestCaseFolder[], folder: TestCaseFolder): TestCaseFolder[] {
  return folders.filter((parent) => canMoveFolder(folders, folder, parent))
}

/** Why the name cannot be sent, or null. The server's rules, in its words. */
export function nameProblem(name: string): string | null {
  const text = name.trim()
  if (!text) return 'Give the folder a name.'
  if (text.includes('/')) return 'A folder\'s name cannot hold a slash (/).'
  return text.length > FOLDER_NAME_MAX ? 'A folder\'s name is at most 100 characters.' : null
}

/** "The 2 folders in it are deleted too. Its 14 test cases move to Shop." */
export function deleteConsequence(folders: readonly TestCaseFolder[], folder: TestCaseFolder): string {
  const below = withBelow(folders, folder.id).size - 1
  const cases = folder.cases + folder.cases_below
  const parent = folderById(folders, folder.parent_id)
  const parts: string[] = []
  if (below > 0) parts.push(`${below === 1 ? 'The folder in it is' : `The ${formatNumber(below)} folders in it are`} deleted too.`)
  // The counts leave deprecated and archived cases out, and those move as well.
  parts.push(`${cases === 0 ? 'Test cases in it' : `Its ${plural(cases, 'test case')}`} ${cases === 1 ? 'moves' : 'move'} to ${parent ? shownPath(parent.path) : 'no folder'}.`)
  return parts.join(' ')
}

/** What follows the pointer while cases are dragged: the one's title, or how many. */
export function casesMovingText(cases: readonly ManagedTestCase[]): string {
  return cases.length === 1 ? cases[0].title : plural(cases.length, 'test case')
}

/** The folder filter as the line over the list says it: "Folder: Shop / Payments, without subfolders". */
export function folderFilterText(folders: readonly TestCaseFolder[], filter: string, subfolders: boolean): string {
  if (filter === NO_FOLDER) return NO_FOLDER_LABEL
  const folder = folderById(folders, filter)
  return `Folder: ${folder ? shownPath(folder.path) : '…'}${subfolders ? '' : ', without subfolders'}`
}

/** What an empty list says when a folder is all that filters it; null when there are other filters too. */
export function emptyFolderText(folders: readonly TestCaseFolder[], filters: CaseFilterState, canMove: boolean): { title: string; hint: string | null } | null {
  if (filters.folder === null || hasCaseFilters({ ...filters, folder: null, subfolders: true })) return null
  if (filters.folder === NO_FOLDER) return { title: 'Every test case is in a folder.', hint: null }
  const folder = folderById(folders, filters.folder)
  if (!folder) return null
  return {
    title: `No test cases in ${folder.name}.`,
    hint: canMove ? 'Drag test cases onto the folder, or select them and choose Move to folder.' : null,
  }
}

/** The toast after cases were moved: "3 test cases moved to Shop / Payments · 1 skipped". */
export function movedText(result: TestCaseBulkResponse, to: TestCaseFolder | null): string {
  const where = to ? `to ${shownPath(to.path)}` : 'out of their folder'
  if (result.changed === 0) {
    const reason = result.results.find((row) => row.reason)?.reason
    return reason ?? (to ? `Already in ${shownPath(to.path)}` : 'Already in no folder')
  }
  const rest = result.skipped + result.not_found
  return `${plural(result.changed, 'test case')} moved ${where}${rest > 0 ? ` · ${formatNumber(rest)} skipped` : ''}`
}

// ── folders from the suites (or feature areas) ──────────────────────────────

export const SET_UP_TITLE = 'Create folders from what your test cases have'
export const SET_UP_TEXT =
  'One folder for each name. Only test cases that are in no folder are moved, and their suite and feature area stay as they are.'
export const SET_UP_FAILED = 'The folders could not be created. Try again.'
export const SET_UP_CHECK_FAILED = 'The test cases could not be read. Try again.'
export const SET_UP_SOURCES: ReadonlyArray<{ value: FolderSetUpSource; label: string; none: string }> = [
  { value: 'suite', label: 'Suites', none: 'suite' },
  { value: 'feature_area', label: 'Feature areas', none: 'feature area' },
]

const noneWord = (source: string): string => SET_UP_SOURCES.find((option) => option.value === source)?.none ?? 'name'

/** "6 folders will be created and 42 test cases moved into folders. 3 test cases have no suite and stay in no folder." */
export function setUpLine(report: FolderSetUpReport): string {
  const word = noneWord(report.source)
  const made = report.cases === 0 && report.folders_new === 0
    ? `No test case outside a folder has a ${word}, so there is nothing to create.`
    : `${plural(report.folders_new, 'folder')} will be created and ${plural(report.cases, 'test case')} moved into folders.`
  if (report.without_value === 0) return made
  return `${made} ${plural(report.without_value, 'test case')} ${report.without_value === 1 ? `has no ${word} and stays` : `have no ${word} and stay`} in no folder.`
}

export function setUpDone(report: FolderSetUpReport): string {
  return `${plural(report.folders_new, 'folder')} created, ${plural(report.cases, 'test case')} moved`
}

/** The import preview: "2 new folders: Shop, Shop / Payments". */
export function newFoldersLine(paths: readonly string[] | undefined, applied: boolean, count = paths?.length ?? 0): string | null {
  if (!paths?.length) return null
  const shown = paths.slice(0, 10).map(shownPath).join(', ')
  const more = count > 10 ? ` and ${formatNumber(count - 10)} more` : ''
  return `${plural(count, 'new folder')}${applied ? ' created' : ''}: ${shown}${more}`
}
