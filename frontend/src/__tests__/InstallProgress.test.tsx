import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { InstallProgress } from '../create/InstallProgress'
import { texts } from '../texts'

afterEach(cleanup)

describe('InstallProgress', () => {
  it('counts a skipped step as complete', () => {
    window.matchMedia = (query: string) =>
      ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList
    render(
      <InstallProgress
        steps={['one', 'two', 'three', 'four']}
        stepStatuses={{ one: 'ok', two: 'skipped', three: 'running', four: 'pending' }}
        currentStep="three"
        checkpoints={[]}
        logs={[]}
        cursor={0}
        reconnectNote={null}
        streamError={null}
        terminal={null}
      />,
    )
    expect(screen.getByText('step 2 of 4')).toBeTruthy()
  })
})

// [reason word, line with {button} filled, detail], copied word for word from the approved table.
const ENDINGS: [string, string, string][] = [
  // row 15
  ["cancelled", "You canceled, so the install stopped. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.", "Your device may keep an unused passkey for this address. You can remove it in the device's passkey settings."],
  // row 18
  ["refused-before-confirm", "The service refused this step. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.", "The service refuses to start when a passkey is already enrolled, and for other reasons. The lines below this message show where it stopped."],
  // row 19
  ["no-answer-before-confirm", "The service didn't answer. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.", "Check your connection. The lines below this message show where it stopped."],
  // row 20
  ["session-ended", "The 10 minutes for this session have passed. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.", "Your device may keep an unused passkey for this address. You can remove it in the device's passkey settings."],
  // row 21
  ["record-ended", "The code stopped working before the 10 minutes ended. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.", "The service ends a code after ten wrong tries, and when it restarts."],
  // row 22
  ["check-stopped", "Something went wrong, so this step stopped. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.", "The installer checks every answer from the service, and one check failed. The lines below this message show which check."],
  // row 23
  ["confirm-refused-first", "The service refused this step. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.", "The service doesn't say why. The session may have ended, or the passkeys may have changed."],
]

/** The details element of the card's info symbol (the log disclosure is a different element). */
function openSymbol() {
  const details = screen.getByText(texts.infoLabel).closest('details') as HTMLDetailsElement
  expect(details.open).toBe(false)
  fireEvent.click(details.querySelector('summary') as HTMLElement)
  expect(details.open).toBe(true)
  return details
}

function stopCard(step: string, error: string) {
  return render(
    <InstallProgress
      steps={[step]}
      stepStatuses={{ [step]: 'error' }}
      currentStep={step}
      checkpoints={[]}
      logs={[]}
      cursor={0}
      reconnectNote={null}
      streamError={null}
      terminal={{ kind: 'error', step, error }}
      onRetry={() => {}}
    />,
  )
}

describe('InstallProgress stop card for the approval step', () => {
  beforeEach(() => {
    window.matchMedia = (query: string) =>
      ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList
  })

  it.each(ENDINGS)('for %s shows the approved line and, once opened, the approved detail', (word, line, detail) => {
    stopCard('approval-first-passkey', word)
    expect(screen.getByText(line)).toBeTruthy()
    expect(openSymbol().textContent).toContain(detail)
  })

  it.each(ENDINGS)('for %s shows no raw word', (word) => {
    stopCard('approval-first-passkey', word)
    expect(document.body.textContent).not.toContain(word)
  })

  it.each(ENDINGS)('for %s shows the reference line only for check-stopped', (word) => {
    stopCard('approval-first-passkey', word)
    expect(openSymbol().textContent?.includes('Reference: checkStopped')).toBe(word === 'check-stopped')
  })

  it('puts the reference line last in the opened detail of check-stopped', () => {
    stopCard('approval-first-passkey', 'check-stopped')
    const last = [...openSymbol().querySelectorAll('p')].pop()
    expect(last?.textContent).toBe('Reference: checkStopped')
  })

  it('reads Retry Approval passkey on the button for this step', () => {
    stopCard('approval-first-passkey', 'record-ended')
    expect(screen.getByRole('button', { name: 'Retry Approval passkey' })).toBeTruthy()
  })

  it('keeps the raw paragraph for task-stopped', () => {
    stopCard('approval-first-passkey', 'task-stopped')
    expect(screen.getByText('Step Approval passkey: task-stopped')).toBeTruthy()
    expect(screen.queryByText(texts.infoLabel)).toBeNull()
  })

  it.each([
    ['confirm-refused-repeat', texts.confirmRefusedRepeat],
    ['ended-after-unknown', texts.endedAfterUnknown],
  ])('keeps the existing paragraph and Retry for %s, an ending with an unknown outcome', (word, approved) => {
    stopCard('approval-first-passkey', word)
    expect(screen.getByText(`Step Approval passkey: ${word}`)).toBeTruthy()
    expect(screen.queryByText(approved)).toBeNull()
    expect(screen.queryByText(texts.infoLabel)).toBeNull()
    expect(screen.getByRole('button', { name: 'Retry Approval passkey' })).toBeTruthy()
  })

  it('keeps the raw paragraph for a word of another step', () => {
    stopCard('workstation', 'record-ended')
    expect(screen.getByText('Step Workstation prep: record-ended')).toBeTruthy()
    expect(screen.queryByText(texts.infoLabel)).toBeNull()
    expect(screen.getByRole('button', { name: 'Retry Workstation prep' })).toBeTruthy()
  })
})
