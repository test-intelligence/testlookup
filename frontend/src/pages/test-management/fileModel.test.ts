/** TM-5 X4, TM-6 L4: what may be attached, and the words around it. */
import { describe, expect, it } from 'vitest'
import { FILE_RULES } from '@/test/planRunMocks'
import { acceptedTypes, attachedText, caseLimits, chooseFiles, fileProblem, isPicture, resultLimits, rulesText, sizeText } from './fileModel'

const LIMITS = resultLimits(FILE_RULES)

const file = (name: string, size = 10) => {
  const made = new File(['x'], name)
  Object.defineProperty(made, 'size', { value: size })
  return made
}

describe('files', () => {
  it.each([[1, '1 KB'], [2048, '2 KB'], [1_572_864, '1.5 MB'], [26_214_400, '25 MB']])('%i bytes read as %s', (bytes, text) => {
    expect(sizeText(bytes)).toBe(text)
  })

  it.each([
    ['shot.png', 10, null],
    ['SHOT.PNG', 10, null],
    ['run.exe', 10, '"run.exe" cannot be attached. Attach an image, a video, a PDF, a ZIP or a text file: jpg, log, png, txt.'],
    ['png', 10, '"png" cannot be attached. Attach an image, a video, a PDF, a ZIP or a text file: jpg, log, png, txt.'],
    ['empty.log', 0, '"empty.log" is empty.'],
    ['big.log', 1024 * 1024 + 1, '"big.log" is larger than 1 MB, the limit for one file.'],
    ['fits.log', 1024 * 1024, null],
  ])('%s of %i bytes', (name, size, problem) => {
    expect(fileProblem(file(name, size), LIMITS)).toBe(problem)
  })

  it('takes what fits and says why the others stay out', () => {
    const chosen = chooseFiles([file('a.png'), file('b.exe'), file('c.png'), file('d.png')], 1, LIMITS)
    expect(chosen.accepted.map((one) => one.name)).toEqual(['a.png', 'c.png'])
    expect(chosen.problems).toEqual([expect.stringContaining('"b.exe" cannot be attached.'), 'A result can have 3 files.'])
    expect(chooseFiles([file('a.png')], 5, LIMITS).accepted).toEqual([])
  })

  it('says what a result and a test case take', () => {
    expect(rulesText(LIMITS)).toBe('Images, videos, PDF, ZIP or text files, up to 1 MB each and 3 for a result.')
    const ofCase = caseLimits({ extensions: ['png'], max_bytes: 2048, per_case: 1 })
    expect(rulesText(ofCase)).toBe('Images, videos, PDF, ZIP or text files, up to 2 KB each and 1 for a test case.')
    expect(chooseFiles([file('a.png'), file('b.png')], 0, ofCase)).toMatchObject({ accepted: [{ name: 'a.png' }], problems: ['A test case can have 1 files.'] })
    expect(acceptedTypes(LIMITS)).toBe('.jpg,.log,.png,.txt')
    expect(attachedText(['a.png'])).toBe('a.png attached')
    expect(attachedText(['a.png', 'b.png'])).toBe('2 files attached')
    expect([isPicture({ media_type: 'image/png' }), isPicture({ media_type: 'text/plain' })]).toEqual([true, false])
  })
})
