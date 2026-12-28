/** TM-5 X7: the words around a result's defects, and the body of a new one. */
import { describe, expect, it } from 'vitest'
import { approvalText, createdText, defectBody, formOf } from './runResultModel'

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
