/**
 * TM-1 I6: several feature files, or a folder of them, go to the import as one
 * `.zip`. Which of the chosen files are packed, under which paths, and what is
 * said when they cannot be.
 */
import { unzipSync } from 'fflate'
import { describe, expect, it } from 'vitest'
import {
  FEATURES_MAX_BYTES, FEATURES_MAX_FILES, FEATURES_ZIP_NAME, NO_FEATURE_IN_FOLDER, ONE_KIND_TEXT, TOO_MANY_BYTES_TEXT,
  TOO_MANY_FILES_TEXT, archiveNameOf, chosenLine, crc32, featureFilesOf, fileToCheck, isOwnFeatureFile, packFeatureFiles,
  pathInFolder, zipOf,
} from './featureArchive'

function chosen(name: string, text = 'Feature: F\n', folderPath?: string): File {
  const file = new File([text], name)
  if (folderPath) Object.defineProperty(file, 'webkitRelativePath', { value: folderPath })
  return file
}

async function unpacked(file: File): Promise<Record<string, string>> {
  const found = unzipSync(new Uint8Array(await file.arrayBuffer()))
  return Object.fromEntries(Object.entries(found).map(([path, bytes]) => [path, new TextDecoder().decode(bytes)]))
}

const FOLDER = [
  chosen('login.feature', 'Feature: Login\n', 'features/login.feature'),
  chosen('Pay.FEATURE', 'Feature: Zahlung über Karte\n', 'features/shop/Pay.FEATURE'),
  chosen('README.md', 'x', 'features/README.md'),
  chosen('steps.py', 'x', 'features/shop/steps.py'),
  chosen('a.feature', 'x', 'features/node_modules/pkg/a.feature'),
  chosen('b.feature', 'x', 'features/.git/b.feature'),
  chosen('._login.feature', 'x', 'features/__MACOSX/._login.feature'),
]

describe('featureArchive', () => {
  it('knows the feature files of the project from those a tool keeps', () => {
    expect(['a.feature', 'shop/Pay.FEATURE', 'a/b/c.feature'].every(isOwnFeatureFile)).toBe(true)
    expect([
      'a.feature.txt', 'feature', 'node_modules/x/a.feature', 'a/node_modules/a.feature', '.git/a.feature',
      'a/.cache/a.feature', 'a/.hidden.feature', '__MACOSX/a.feature', 'a/._b.feature', '',
    ].some(isOwnFeatureFile)).toBe(false)
  })

  it('reads a path from the chosen folder on, so the folder itself can have any name', () => {
    expect(FOLDER.map(pathInFolder).slice(0, 2)).toEqual(['login.feature', 'shop/Pay.FEATURE'])
    expect(pathInFolder(chosen('a.feature'))).toBe('a.feature')
    const hidden = [chosen('a.feature', 'x', '.features/a.feature'), chosen('b.feature', 'x', 'node_modules/b.feature')]
    expect(featureFilesOf(hidden)).toHaveLength(2)
    expect(featureFilesOf(FOLDER).map((file) => file.name)).toEqual(['login.feature', 'Pay.FEATURE'])
  })

  it('puts the files in the order of their paths, as the server numbers them', () => {
    const listed = ['shop/returns.feature', 'Shop/a.feature', 'login.feature', 'shop/Checkout.feature', 'shop/checkout.feature']
    const sorted = featureFilesOf(listed.map((path) => chosen(path.split('/').pop() as string, 'x', `features/${path}`)))
    expect(sorted.map(pathInFolder)).toEqual(['login.feature', 'Shop/a.feature', 'shop/Checkout.feature', 'shop/checkout.feature', 'shop/returns.feature'])
  })

  it('names the archive after the folder and says what was chosen', () => {
    const features = featureFilesOf(FOLDER)
    expect([archiveNameOf(features), chosenLine(features)]).toEqual(['features.zip', '2 feature files from the folder features'])
    const loose = [chosen('a.feature'), chosen('b.feature'), chosen('c.feature')]
    expect([archiveNameOf(loose), chosenLine(loose)]).toEqual([FEATURES_ZIP_NAME, '3 feature files'])
    expect(chosenLine([FOLDER[0]])).toBe('1 feature file from the folder features')
  })

  it('gives the CRC-32 that every zip reader checks', () => {
    const of = (text: string) => crc32(new TextEncoder().encode(text)).toString(16)
    expect([of(''), of('123456789'), of('The quick brown fox jumps over the lazy dog'), of('Zahlung über Karte')])
      .toEqual(['0', 'cbf43926', '414fa339', '54770a0d'])    // as Python's zlib.crc32 gives them
    expect(crc32(new Uint8Array(70_000).fill(0xff)).toString(16)).toBe('80f95a0a')
  })

  it('writes the three records of a zip, byte for byte', () => {
    const bytes = new TextEncoder().encode('Feature: é\n')
    const zip = zipOf([{ path: 'ü.feature', bytes }])
    const view = new DataView(zip.buffer)
    const name = new TextEncoder().encode('ü.feature')
    const listAt = 30 + name.length + bytes.length
    // Before the file: the signature, stored, names in UTF-8, the CRC and the size twice.
    expect([view.getUint32(0, true), view.getUint16(6, true), view.getUint16(8, true)]).toEqual([0x04034b50, 0x0800, 0])
    expect([view.getUint32(14, true), view.getUint32(18, true), view.getUint32(22, true)]).toEqual([crc32(bytes), bytes.length, bytes.length])
    // A zip has no "no date": day and month 0 are not a date, and some readers refuse them. It is 1 January 1980, at 0:00.
    expect([view.getUint16(10, true), view.getUint16(12, true)]).toEqual([0, (0 << 9) | (1 << 5) | 1])
    expect([view.getUint16(listAt + 12, true), view.getUint16(listAt + 14, true)]).toEqual([0, 0x0021])
    expect([...zip.slice(30, 30 + name.length)]).toEqual([...name])
    expect([...zip.slice(30 + name.length, listAt)]).toEqual([...bytes])
    expect([...zip.slice(listAt + 46, listAt + 46 + name.length)]).toEqual([...name])
    // The list of files says the same, and where the file starts.
    expect([view.getUint32(listAt, true), view.getUint16(listAt + 8, true), view.getUint32(listAt + 16, true)]).toEqual([0x02014b50, 0x0800, crc32(bytes)])
    expect([view.getUint32(listAt + 20, true), view.getUint32(listAt + 24, true), view.getUint32(listAt + 42, true)]).toEqual([bytes.length, bytes.length, 0])
    // The end: one file, the length of the list and where it starts, and nothing after it.
    const end = listAt + 46 + name.length
    expect([view.getUint32(end, true), view.getUint16(end + 8, true), view.getUint16(end + 10, true)]).toEqual([0x06054b50, 1, 1])
    expect([view.getUint32(end + 12, true), view.getUint32(end + 16, true), zip.length]).toEqual([46 + name.length, listAt, end + 22])
    expect([...zipOf([{ path: 'ü.feature', bytes }])]).toEqual([...zip])
  })

  it('packs an empty choice and an empty file as a zip too', () => {
    expect(unzipSync(zipOf([]))).toEqual({})
    expect(unzipSync(zipOf([{ path: 'a.feature', bytes: new Uint8Array(0) }, { path: 'b/c.feature', bytes: new Uint8Array([65]) }])))
      .toEqual({ 'a.feature': new Uint8Array(0), 'b/c.feature': new Uint8Array([65]) })
    // Each file starts where the list says, the second one after the whole of the first.
    const two = zipOf([{ path: 'a', bytes: new Uint8Array([1, 2, 3]) }, { path: 'bb', bytes: new Uint8Array([4]) }])
    const listAt = 30 + 1 + 3 + 30 + 2 + 1
    const view = new DataView(two.buffer)
    expect([view.getUint32(listAt + 42, true), view.getUint32(listAt + 47 + 42, true)]).toEqual([0, 34])
    expect([view.getUint32(34, true), view.getUint16(two.length - 12, true)]).toEqual([0x04034b50, 2])
  })

  it('packs each file under its path, as a zip any reader takes', async () => {
    const packed = await packFeatureFiles(featureFilesOf(FOLDER))
    expect([packed.name, packed.type]).toEqual(['features.zip', 'application/zip'])
    expect(await unpacked(packed)).toEqual({ 'login.feature': 'Feature: Login\n', 'shop/Pay.FEATURE': 'Feature: Zahlung über Karte\n' })
  })

  it('sends one chosen file as it is', async () => {
    const one = chosen('cases.csv', 'Title\n')
    expect(await fileToCheck([one], false)).toEqual({ file: one, packed: null })
    const feature = chosen('login.feature')
    expect(await fileToCheck([feature], false)).toEqual({ file: feature, packed: null })
  })

  it('packs several feature files, and a folder with the other files left out', async () => {
    const several = await fileToCheck([chosen('a.feature', 'Feature: A\n'), chosen('b.feature', 'Feature: B\n')], false)
    if (typeof several === 'string') throw new Error(several)
    expect([several.file.name, several.packed]).toEqual([FEATURES_ZIP_NAME, '2 feature files'])
    expect(Object.keys(await unpacked(several.file))).toEqual(['a.feature', 'b.feature'])

    // A folder with one file is still a folder: its feature file is packed, and another file is not sent as it is.
    const lone = await fileToCheck([chosen('a.feature', 'Feature: A\n', 'specs/a.feature')], true)
    if (typeof lone === 'string') throw new Error(lone)
    expect([lone.file.name, lone.packed]).toEqual(['specs.zip', '1 feature file from the folder specs'])
    expect(await unpacked(lone.file)).toEqual({ 'a.feature': 'Feature: A\n' })
    expect(await fileToCheck([chosen('cases.csv', 'Title\n', 'specs/cases.csv')], true)).toBe(NO_FEATURE_IN_FOLDER)

    const folder = await fileToCheck(FOLDER, true)
    if (typeof folder === 'string') throw new Error(folder)
    expect([folder.file.name, folder.packed]).toEqual(['features.zip', '2 feature files from the folder features'])
    expect(Object.keys(await unpacked(folder.file))).toEqual(['login.feature', 'shop/Pay.FEATURE'])
    // A folder with one feature file is still a folder: its row says the file.
    const single = await fileToCheck([FOLDER[0], FOLDER[2]], true)
    expect(typeof single === 'string' ? single : single.file.name).toBe('features.zip')
  })

  it('says why a choice is not imported, before anything is read', async () => {
    expect(await fileToCheck([chosen('a.feature'), chosen('cases.csv')], false)).toBe(ONE_KIND_TEXT)
    expect(await fileToCheck([chosen('a.csv'), chosen('b.csv')], false)).toBe(ONE_KIND_TEXT)
    expect(await fileToCheck([FOLDER[2], FOLDER[4]], true)).toBe(NO_FEATURE_IN_FOLDER)
    expect(await fileToCheck(Array(FEATURES_MAX_FILES + 1).fill(chosen('a.feature')), false)).toBe(TOO_MANY_FILES_TEXT)
    const large = chosen('a.feature')
    Object.defineProperty(large, 'size', { value: FEATURES_MAX_BYTES / 2 + 1 })
    Object.defineProperty(large, 'arrayBuffer', { value: () => { throw new Error('it was read') } })
    expect(await fileToCheck([large, large], false)).toBe(TOO_MANY_BYTES_TEXT)
  })
})
