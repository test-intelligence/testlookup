/**
 * TM-1 I6 — several feature files, or a folder of them, as the ONE `.zip` the
 * import takes. The server reads every `.feature` file of such an archive.
 *
 * The zip is written here, without compression, and not by the `fflate` that
 * the report upload uses. Shared between the two, that library becomes a file
 * of its own, and the name of every such file is part of the script of the
 * first load, which has about 200 bytes left (`scripts/check-bundle-budget.mjs`).
 * Feature files are small text, and a zip without compression is three kinds
 * of record: one before each file, the list of the files, and the end.
 */
import { formatNumber } from '@/utils/formatters'

export const FEATURES_ZIP_NAME = 'feature-files.zip'
export const FOLDER_LABEL = 'Choose a folder'
export const NO_FEATURE_IN_FOLDER = 'The folder has no .feature file.'
export const ONE_KIND_TEXT = 'Choose one CSV, Excel, XML or .zip file, or feature files only.'
/** = the server's limits for the feature files of one import (`JOB_MAX_ARCHIVE_BYTES`, `IMPORT_ARCHIVE_MAX_ENTRIES`). */
export const FEATURES_MAX_BYTES = 20 * 1024 * 1024
export const FEATURES_MAX_FILES = 20_000
export const TOO_MANY_BYTES_TEXT = 'The feature files come to more than 20 MB together. Import them in parts.'
export const TOO_MANY_FILES_TEXT = 'There are more than 20,000 feature files. Import them in parts.'
export const FILES_NOT_READ_TEXT = 'The files could not be read. Choose them again.'

/** A chosen file: `webkitRelativePath` is its path from the chosen folder on ("" when files were chosen one by one). */
export type ChosenFile = Pick<File, 'name' | 'size' | 'arrayBuffer'> & { webkitRelativePath?: string }

const NOT_OWN_FOLDERS = new Set(['node_modules', '__MACOSX'])

/** The file's path inside the chosen folder: `features/shop/pay.feature` of the folder `features` is `shop/pay.feature`. */
export function pathInFolder(file: ChosenFile): string {
  const parts = (file.webkitRelativePath ?? '').split('/').filter(Boolean)
  return parts.length > 1 ? parts.slice(1).join('/') : file.name
}

/** A feature file of the project's own: not one a package manager or a tool keeps (the server leaves those out too). */
export function isOwnFeatureFile(path: string): boolean {
  const parts = path.split('/').filter(Boolean)
  const name = parts[parts.length - 1] ?? ''
  return name.toLowerCase().endsWith('.feature') && !parts.some((part) => part.startsWith('.') || NOT_OWN_FOLDERS.has(part))
}

/** Capitals aside, then as written: the order the server numbers the rows in, whatever order the browser lists a folder in. */
function byPath(a: ChosenFile, b: ChosenFile): number {
  const [one, other] = [pathInFolder(a), pathInFolder(b)]
  const [low, lowOther] = [one.toLowerCase(), other.toLowerCase()]
  if (low !== lowOther) return low < lowOther ? -1 : 1
  return one < other ? -1 : one > other ? 1 : 0
}

/** The feature files among the chosen ones, in the order of their paths. */
export function featureFilesOf<T extends ChosenFile>(files: readonly T[]): T[] {
  return files.filter((file) => isOwnFeatureFile(pathInFolder(file))).sort(byPath)
}

/** The folder the files were chosen as, or null when they were chosen one by one. */
function folderOf(files: readonly ChosenFile[]): string | null {
  const parts = (files[0]?.webkitRelativePath ?? '').split('/').filter(Boolean)
  return parts.length > 1 ? parts[0] : null
}

/** "checkout.zip" for the folder `checkout`; `FEATURES_ZIP_NAME` for files chosen one by one. */
export function archiveNameOf(files: readonly ChosenFile[]): string {
  const folder = folderOf(files)
  return folder ? `${folder}.zip` : FEATURES_ZIP_NAME
}

/** "14 feature files from the folder checkout" / "3 feature files". */
export function chosenLine(files: readonly ChosenFile[]): string {
  const count = `${formatNumber(files.length)} feature ${files.length === 1 ? 'file' : 'files'}`
  const folder = folderOf(files)
  return folder ? `${count} from the folder ${folder}` : count
}

const CRC_TABLE = Uint32Array.from({ length: 256 }, (_, index) => {
  let value = index
  for (let bit = 0; bit < 8; bit += 1) value = value & 1 ? (value >>> 1) ^ 0xedb88320 : value >>> 1
  return value >>> 0
})

/** The CRC-32 a zip keeps of each file; a reader refuses a file whose bytes do not give it. */
export function crc32(bytes: Uint8Array): number {
  let crc = 0xffffffff
  for (let at = 0; at < bytes.length; at += 1) crc = CRC_TABLE[(crc ^ bytes[at]) & 0xff] ^ (crc >>> 8)
  return (crc ^ 0xffffffff) >>> 0
}

export interface PackedFile {
  path: string
  bytes: Uint8Array
}

const UTF8_NAMES = 0x0800
const STORED = 0
/** 1 January 1980, the first day a zip can say: the same files always give the same zip. */
const NO_DATE = 0x0021

/** The fields that the record before a file and its line in the list of files share. */
function described(view: DataView, at: number, file: PackedFile, name: Uint8Array, crc: number): void {
  view.setUint16(at, 20, true)                      // readable by: zip 2.0
  view.setUint16(at + 2, UTF8_NAMES, true)
  view.setUint16(at + 4, STORED, true)
  view.setUint16(at + 6, 0, true)                   // time
  view.setUint16(at + 8, NO_DATE, true)
  view.setUint32(at + 10, crc, true)
  view.setUint32(at + 14, file.bytes.length, true)  // size as stored
  view.setUint32(at + 18, file.bytes.length, true)  // size
  view.setUint16(at + 22, name.length, true)
  view.setUint16(at + 24, 0, true)                  // no extra field
}

/** The files as the bytes of a `.zip`: stored as they are, their paths in UTF-8. At most 65,535 files and 4 GB. */
export function zipOf(files: readonly PackedFile[]): Uint8Array {
  const names = files.map((file) => new TextEncoder().encode(file.path))
  const listAt = files.reduce((sum, file, index) => sum + 30 + names[index].length + file.bytes.length, 0)
  const listBytes = names.reduce((sum, name) => sum + 46 + name.length, 0)
  const out = new Uint8Array(listAt + listBytes + 22)
  const view = new DataView(out.buffer)
  let at = 0
  let line = listAt
  files.forEach((file, index) => {
    const name = names[index]
    const crc = crc32(file.bytes)
    view.setUint32(line, 0x02014b50, true)          // a line of the list of files
    view.setUint16(line + 4, 20, true)              // written by: zip 2.0
    described(view, line + 6, file, name, crc)
    view.setUint32(line + 42, at, true)             // where the file's own record starts
    out.set(name, line + 46)
    line += 46 + name.length
    view.setUint32(at, 0x04034b50, true)            // the record before the file
    described(view, at + 4, file, name, crc)
    out.set(name, at + 30)
    out.set(file.bytes, at + 30 + name.length)
    at += 30 + name.length + file.bytes.length
  })
  view.setUint32(line, 0x06054b50, true)            // the end
  view.setUint16(line + 8, files.length, true)
  view.setUint16(line + 10, files.length, true)
  view.setUint32(line + 12, listBytes, true)
  view.setUint32(line + 16, listAt, true)
  return out
}

/** The feature files as one `.zip` file, each under its path in the chosen folder. */
export async function packFeatureFiles(files: readonly ChosenFile[]): Promise<File> {
  const packed: PackedFile[] = []
  for (const file of files) packed.push({ path: pathInFolder(file), bytes: new Uint8Array(await file.arrayBuffer()) })
  return new File([zipOf(packed) as BlobPart], archiveNameOf(files), { type: 'application/zip' })
}

export interface FileToCheck {
  file: File
  /** What the file was packed from ("14 feature files from the folder checkout"); null for a file sent as it is. */
  packed: string | null
}

/**
 * What the import checks for the files a person chose: the one file as it
 * is, several feature files (or a folder's) as one `.zip`, or the sentence
 * that says why they are not imported.
 */
export async function fileToCheck(files: readonly File[], folder: boolean): Promise<FileToCheck | string> {
  if (!folder && files.length === 1) return { file: files[0], packed: null }
  const features = featureFilesOf(files)
  if (folder && features.length === 0) return NO_FEATURE_IN_FOLDER
  if (features.length !== files.length && !folder) return ONE_KIND_TEXT
  if (features.length > FEATURES_MAX_FILES) return TOO_MANY_FILES_TEXT
  if (features.reduce((sum, file) => sum + file.size, 0) > FEATURES_MAX_BYTES) return TOO_MANY_BYTES_TEXT
  return { file: await packFeatureFiles(features), packed: chosenLine(features) }
}
