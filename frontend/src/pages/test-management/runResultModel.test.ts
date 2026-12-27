/** TM-5 X4, X7: what may be attached, the words around files and defects, and the body of a new defect. */
import { describe, expect, it } from 'vitest'
import { FILE_RULES } from '@/test/planRunMocks'
import {
  acceptedTypes, approvalText, attachedText, chooseFiles, createdText, defectBody, fileProblem, formOf, isPicture, rulesText, sizeText,
} from './runResultModel'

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
    expect(fileProblem(file(name, size), FILE_RULES)).toBe(problem)
  })

  it('takes what fits and says why the others stay out', () => {
    const chosen = chooseFiles([file('a.png'), file('b.exe'), file('c.png'), file('d.png')], 1, FILE_RULES)
    expect(chosen.accepted.map((one) => one.name)).toEqual(['a.png', 'c.png'])
    expect(chosen.problems).toEqual([expect.stringContaining('"b.exe" cannot be attached.'), 'A result can have 3 files.'])
    expect(chooseFiles([file('a.png')], 5, FILE_RULES).accepted).toEqual([])
  })

  it('says what a result takes', () => {
    expect(rulesText(FILE_RULES)).toBe('Images, videos, PDF, ZIP or text files, up to 1 MB each and 3 for a result.')
    expect(acceptedTypes(FILE_RULES)).toBe('.jpg,.log,.png,.txt')
    expect(attachedText(['a.png'])).toBe('a.png attached')
    expect(attachedText(['a.png', 'b.png'])).toBe('2 files attached')
    expect([isPicture({ media_type: 'image/png' }), isPicture({ media_type: 'text/plain' })]).toEqual([true, false])
  })
})

describe('defects', () => {
  const draft = { title: 'Pay by card: step 2 failed', description: 'Steps:', severity: 'P2' as const, component: null, always_reviewed: false }

  it('the form starts with the draft, and an empty field is left out of the body', () => {
    const form = formOf(draft)
    expect(defectBody(form)).toEqual({ title: draft.title, description: 'Steps:', severity: 'P2', file_in_jira: false })
    expect(defectBody({ ...form, title: '  ab ' })).toBeNull()
    expect(defectBody({ ...form, title: ' A title ', description: ' ', component: ' Checkout ', fileInJira: true }))
      .toEqual({ title: 'A title', component: 'Checkout', severity: 'P2', file_in_jira: true })
  })

  it.each([
    ['P2', false, false, 'It is added to the Defects page.'],
    ['P0', false, false, 'P0 and P1 defects are approved by a QA lead in Inbox › Approvals first.'],
    ['P3', false, true, 'A QA lead approves it in Inbox › Approvals first.'],
    ['P3', true, false, 'A QA lead approves it in Inbox › Approvals first. The Jira issue is filed then.'],
  ] as const)('%s, in Jira %s, always reviewed %s', (severity, fileInJira, always, text) => {
    expect(approvalText({ severity, fileInJira }, { always_reviewed: always })).toBe(text)
  })

  it('says after the save whether it waits', () => {
    expect(createdText({ waits_for_review: true })).toBe('Defect created. It waits for a QA lead to approve it.')
    expect(createdText({ waits_for_review: false })).toBe('Defect created')
  })
})
