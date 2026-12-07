import { describe, expect, it } from 'vitest'
import { fill, say, texts, type TextKey } from '../texts'

// The operator-approved table, copied word for word (row 5, signalMissing, is not an installer screen).
const APPROVED: Record<string, string> = {
  stepTitle: "Set up the approval passkey",
  stepName: "Approval passkey",
  skipped: "This install doesn't include the approval page, so the installer skipped this step.",
  skippedDetail: "The install goes on. The approval passkey isn't set up.",
  reportMissing: "The approval service hasn't reported that it's ready. Select {button} to ask again.",
  reportMissingDetail: "The install stays paused until the service reports that it's ready.",
  starting: "Starting this step.",
  scanLine: "Scan the QR code with your device, then enter the 8-character code shown here. The installer shows the 8-character code only on this screen.",
  scanQrLabel: "QR code that opens the page on your device",
  scanAddressLabel: "Page address",
  scanCodeLabel: "8-character code to enter on your device",
  scanWait: "At the last check, the installer was waiting for an approval passkey on your device. A session lasts 10 minutes.",
  compareLine: "Does your device show these 16 characters?",
  compareCharactersLabel: "The 16 characters",
  confirming: "Working on your answer.",
  cancelled: "You canceled, so the install stopped. The installer didn't add an approval passkey. To start again, select {button}.",
  cancelledDetail: "Your device may keep an unused passkey for this address. You can remove it in the device's passkey settings.",
  enrolled: "The approval passkey is enrolled.",
  warning: "Add an approval passkey that lives in another account. Keep at least two approval passkeys, so a lost device or account doesn't lock you out.",
  warningDetail: "This screen doesn't know which account holds this passkey.",
  refusedBeforeConfirm: "The service refused this step. The installer didn't add an approval passkey. To start again, select {button}.",
  refusedBeforeConfirmDetail: "The service refuses to start when a passkey is already enrolled, and for other reasons. The lines below this message show where it stopped.",
  noAnswerBeforeConfirm: "The service didn't answer. The installer didn't add an approval passkey. To start again, select {button}.",
  noAnswerBeforeConfirmDetail: "Check your connection. The lines below this message show where it stopped.",
  sessionEnded: "The 10 minutes for this session have passed. The installer didn't add an approval passkey. To start again, select {button}.",
  sessionEndedDetail: "Your device may keep an unused passkey for this address. You can remove it in the device's passkey settings.",
  recordEnded: "The code stopped working before the 10 minutes ended. The installer didn't add an approval passkey. To start again, select {button}.",
  recordEndedDetail: "The service ends a code after ten wrong tries, and when it restarts.",
  checkStopped: "Something went wrong, so this step stopped. The installer didn't add an approval passkey. To start again, select {button}.",
  checkStoppedDetail: "The installer checks every answer from the service. The lines below this message show what stopped this step.",
  confirmRefusedFirst: "The service refused this step. The installer didn't add an approval passkey. To start again, select {button}.",
  confirmRefusedFirstDetail: "The service doesn't say why. The session may have ended, or the passkeys may have changed.",
  confirmRefusedRepeat: "The service refused this step, and the installer doesn't know the result. To check, select {button}.",
  confirmRefusedRepeatDetail: "The session may have ended, or the passkeys may have changed. {button} asks the service before it starts a new session.",
  confirmUnknown: "The service hasn't said that this change is done. Keep this screen open and select 'Try again', and don't start a new session until you know the result.",
  confirmUnknownDetail: "Try again first asks the service for the result. If the service reports the change as done, the install goes on. If not, the change may still be in progress. Until it finishes, the service can't add or remove an approval passkey.",
  noAnswerAtConfirm: "The service didn't answer. Select 'Try again' to ask for the result, and don't start a new session until you know the result.",
  noAnswerAtConfirmDetail: "Try again first asks the service for the result. This step may or may not have worked. Check your connection.",
  endedAfterUnknown: "The installer couldn't learn the result of this session. To check, select {button}.",
  endedAfterUnknownDetail: "The service may have enrolled the approval passkey without telling the installer. {button} asks the service before it starts a new session.",
  changePending: "The approval passkey's enrollment hasn't finished. To check again, select {button}.",
  changePendingDetail: "Until it finishes, the service can't add or remove a passkey.",
  noAnswerAtResult: "The service didn't answer when the installer asked for the result. Select 'Try again' to ask again, and don't start a new session until you know the result.",
  noAnswerAtResultDetail: "This step may or may not have worked. Check your connection.",
  matchButton: "Yes, they match",
  cancelButton: "No, cancel",
  tryAgainButton: "Try again",
  checkAgainButton: "Check again",
  skippedLabel: "Skipped",
  retryButton: "Retry {step}",
  warningWord: "Recommended",
  infoLabel: "More about this message",
  referenceLine: "Reference: {reference}",
  stepNamePasskey: "Sign-in passkey",
  stepNameInitialPasskey: "First sign-in passkey",
  stepNameSetupRequest: "Setup request",
  passkeyChromeWarning: "On desktop Chrome/Chromium, sign-in passkey enrollment can fail silently if the DMF Local CA isn't trusted. If the count stays below the required number, complete the CA-trust step (\"Prepare your workstation\") or try another browser, then check again.",
  passkeyCount: "Sign-in passkeys confirmed: {confirmed}/{required}",
  passkeyStationNote: "The station stays active until the sign-in passkey check confirms the required count.",
  passkeyNotComplete: "Sign-in passkey enrollment isn't complete yet ({status}).",
}

const KEYS = [
  'stepTitle',
  'stepName',
  'skipped',
  'skippedDetail',
  'reportMissing',
  'reportMissingDetail',
  'starting',
  'scanLine',
  'scanQrLabel',
  'scanAddressLabel',
  'scanCodeLabel',
  'scanWait',
  'compareLine',
  'compareCharactersLabel',
  'confirming',
  'cancelled',
  'cancelledDetail',
  'enrolled',
  'warning',
  'warningDetail',
  'refusedBeforeConfirm',
  'refusedBeforeConfirmDetail',
  'noAnswerBeforeConfirm',
  'noAnswerBeforeConfirmDetail',
  'sessionEnded',
  'sessionEndedDetail',
  'recordEnded',
  'recordEndedDetail',
  'checkStopped',
  'checkStoppedDetail',
  'confirmRefusedFirst',
  'confirmRefusedFirstDetail',
  'confirmRefusedRepeat',
  'confirmRefusedRepeatDetail',
  'confirmUnknown',
  'confirmUnknownDetail',
  'noAnswerAtConfirm',
  'noAnswerAtConfirmDetail',
  'endedAfterUnknown',
  'endedAfterUnknownDetail',
  'changePending',
  'changePendingDetail',
  'noAnswerAtResult',
  'noAnswerAtResultDetail',
  'matchButton',
  'cancelButton',
  'tryAgainButton',
  'checkAgainButton',
  'skippedLabel',
  'retryButton',
  'warningWord',
  'infoLabel',
  'referenceLine',
  'stepNamePasskey',
  'stepNameInitialPasskey',
  'stepNameSetupRequest',
  'passkeyChromeWarning',
  'passkeyCount',
  'passkeyStationNote',
  'passkeyNotComplete',
]

describe('texts', () => {
  it('holds exactly the 60 keys of the approved table', () => {
    expect(Object.keys(texts).sort()).toEqual([...KEYS].sort())
    expect(KEYS).toHaveLength(60)
  })

  it.each(KEYS)('the text of %s is the approved text, word for word', (key) => {
    expect(texts[key as TextKey]).toBe(APPROVED[key])
  })

  it('say throws on an unknown key', () => {
    expect(() => say('nope' as TextKey)).toThrow('no text for key nope')
  })

  it('fill throws on a placeholder with no value', () => {
    expect(() => fill('Retry {step}', {})).toThrow('no value for {step}')
    expect(() => say('retryButton')).toThrow('no value for {step}')
  })

  it('fill puts each value in its placeholder', () => {
    expect(fill('Retry {step}', { step: 'Approval passkey' })).toBe('Retry Approval passkey')
  })

  it('say returns the detail for a key with a Detail key and undefined for another', () => {
    expect(say('skipped').detail).toBe(texts.skippedDetail)
    expect(say('confirming')).toEqual({ line: 'Working on your answer.', detail: undefined })
  })

  it('every placeholder in the table is button, step, characters, reference, confirmed, required or status', () => {
    const names = Object.values(texts).flatMap((text) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]))
    expect(names.length).toBeGreaterThan(0)
    for (const name of names) expect(['button', 'step', 'characters', 'reference', 'confirmed', 'required', 'status']).toContain(name)
  })

  it('referenceLine is Reference: {reference}', () => {
    expect(texts.referenceLine).toBe('Reference: {reference}')
    expect(fill(texts.referenceLine, { reference: 'checkStopped' })).toBe('Reference: checkStopped')
  })
})
