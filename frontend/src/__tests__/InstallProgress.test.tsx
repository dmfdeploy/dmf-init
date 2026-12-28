import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { InstallProgress, stepDisplayName } from '../create/InstallProgress'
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
      onCheckAgain={() => {}}
        terminal={null}
      />,
    )
    expect(screen.getByText('step 2 of 4')).toBeTruthy()
  })
})

describe('stepDisplayName', () => {
  it('names the passkey, initial-passkey and setup-request steps from the table', () => {
    expect(stepDisplayName('passkey')).toBe('Sign-in passkey')
    expect(stepDisplayName('initial-passkey')).toBe('First sign-in passkey')
    expect(stepDisplayName('setup-request')).toBe('Setup request')
  })
})

const BUTTON_SENTENCE = "The installer didn't add an approval passkey. To start again, select Retry Approval passkey."

// [reason word, approved line or null, approved detail or null, shows the reference line].
// A null line means the card keeps the existing paragraph.
const ENDINGS: [string, string | null, string | null, boolean][] = [
  [
    'refused-before-confirm',
    `The service refused this step. ${BUTTON_SENTENCE}`,
    'The service refuses to start when a passkey is already enrolled, and for other reasons. The lines below this message show where it stopped.',
    false,
  ],
  [
    'no-answer-before-confirm',
    `The service didn't answer. ${BUTTON_SENTENCE}`,
    'Check your connection. The lines below this message show where it stopped.',
    false,
  ],
  [
    'check-stopped',
    `Something went wrong, so this step stopped. ${BUTTON_SENTENCE}`,
    'The installer checks every answer from the service. The lines below this message show what stopped this step.',
    true,
  ],
  [
    'confirm-refused-first',
    `The service refused this step. ${BUTTON_SENTENCE}`,
    "The service doesn't say why. The session may have ended, or the passkeys may have changed.",
    false,
  ],
  [
    'cancelled',
    "You canceled, so the install stopped. The installer didn't add an approval passkey. To start again, select Retry Approval passkey.",
    "Your device may keep an unused passkey for this address. You can remove it in the device's passkey settings.",
    false,
  ],
  [
    'session-ended',
    `The 10 minutes for this session have passed. ${BUTTON_SENTENCE}`,
    "Your device may keep an unused passkey for this address. You can remove it in the device's passkey settings.",
    false,
  ],
  [
    'record-ended',
    `The code stopped working before the 10 minutes ended. ${BUTTON_SENTENCE}`,
    'The service ends a code after ten wrong tries, and when it restarts.',
    false,
  ],
  [
    'confirm-refused-repeat',
    "The service refused this step, and the installer doesn't know the result. To check, select Retry Approval passkey.",
    'The session may have ended, or the passkeys may have changed. Retry Approval passkey asks the service before it starts a new session.',
    false,
  ],
  [
    'ended-after-unknown',
    "The installer couldn't learn the result of this session. To check, select Retry Approval passkey.",
    'The service may have enrolled the approval passkey without telling the installer. Retry Approval passkey asks the service before it starts a new session.',
    false,
  ],
  [
    'change-pending',
    "The approval passkey's enrollment hasn't finished. To check again, select Retry Approval passkey.",
    "Until it finishes, the service can't add or remove a passkey.",
    false,
  ],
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
      onCheckAgain={() => {}}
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

  it.each(ENDINGS)('for %s shows the expected text', (word, line, detail, reference) => {
    stopCard('approval-first-passkey', word)
    expect(screen.getByRole('button', { name: 'Retry Approval passkey' })).toBeTruthy()
    if (line === null) {
      expect(screen.getByText(`Step Approval passkey: ${word}`)).toBeTruthy()
      expect(screen.queryByText(texts.infoLabel)).toBeNull()
      return
    }
    expect(screen.getByText(line)).toBeTruthy()
    expect(document.body.textContent).not.toContain(word)
    if (detail === null && !reference) {
      expect(screen.queryByText(texts.infoLabel)).toBeNull()
      return
    }
    const opened = openSymbol().textContent ?? ''
    if (detail === null) {
      expect(opened).not.toContain('The installer checks every answer')
      expect(opened).not.toContain('The lines below this message')
    } else {
      expect(opened).toContain(detail)
    }
    expect(opened.includes('Reference: checkStopped')).toBe(reference)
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

  it('keeps the raw paragraph for a word of another step', () => {
    stopCard('workstation', 'record-ended')
    expect(screen.getByText('Step Workstation prep: record-ended')).toBeTruthy()
    expect(screen.queryByText(texts.infoLabel)).toBeNull()
    expect(screen.getByRole('button', { name: 'Retry Workstation prep' })).toBeTruthy()
  })
})
