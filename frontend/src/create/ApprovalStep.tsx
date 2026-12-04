import { useState } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import { InfoSymbol } from '../shared/InfoSymbol'
import type { EnrollmentRecord } from '../hooks/useEnrollment'
import { fill, say, texts, type TextKey } from '../texts'

export type ApprovalPauseId = 'approval-service-wait' | 'approval-compare'
export type CompareAction = 'match' | 'cancel' | 'again'

type ApprovalStepProps = {
  record: EnrollmentRecord | null
  pauseId: ApprovalPauseId | null
  enrolled: boolean
  busy: boolean
  onServiceRetry: () => void
  onCompare: (action: CompareAction) => void
}

const NOTICE_KEY: Record<string, TextKey> = {
  'not-finished': 'confirmUnknown',
  'no-answer': 'noAnswerAtConfirm',
  'no-answer-result': 'noAnswerAtResult',
}

const BUTTON =
  'rounded-lg border border-accent/30 bg-accent px-4 py-2 text-sm font-semibold text-bg transition hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-60'
const BUTTON_PLAIN =
  'rounded-lg border border-border bg-white/5 px-4 py-2 text-sm font-semibold text-text transition hover:bg-white/8 disabled:cursor-not-allowed disabled:opacity-60'

function Say({ id, values }: { id: TextKey; values?: Record<string, string> }) {
  const { line, detail } = say(id, values)
  return <InfoSymbol line={line} detail={detail} />
}

/** The approval passkey step's screens. It draws what it is given and remembers only whether the last compare action was a cancel. */
export function ApprovalStep({ record, pauseId, enrolled, busy, onServiceRetry, onCompare: onAction }: ApprovalStepProps) {
  const [cancelled, setCancelled] = useState(false)
  const onCompare = (action: CompareAction) => {
    setCancelled(action === 'cancel')
    onAction(action)
  }

  if (enrolled) return <Say id="enrolled" />

  const atCompare = pauseId === 'approval-compare' && record?.stage === 'compare'
  const notice = atCompare ? NOTICE_KEY[record.notice] : undefined

  return (
    <section role="region" aria-label={texts.stepTitle} aria-live="polite" className="grid gap-3 rounded-lg border border-border bg-panel p-4">
      <h2 className="text-base font-semibold text-text">{texts.stepTitle}</h2>

      {pauseId === 'approval-service-wait' && (
        <>
          <InfoSymbol line={fill(texts.reportMissing, { button: texts.checkAgainButton })} />
          <div>
            <button type="button" disabled={busy} onClick={onServiceRetry} className={BUTTON}>
              {texts.checkAgainButton}
            </button>
          </div>
        </>
      )}

      {pauseId === null && record === null && <p>{texts.starting}</p>}

      {pauseId === null && record?.stage === 'waiting' && (
        <div className="grid gap-3">
          <p>{texts.scanLine}</p>
          <div className="w-fit rounded-md border border-border bg-white p-2">
            <QRCodeSVG value={record.link} size={160} level="M" role="img" aria-label={texts.scanQrLabel} />
          </div>
          <p>
            <span className="text-muted">{texts.scanAddressLabel}: </span>
            <code className="break-all">{record.link}</code>
          </p>
          <p>
            <span className="text-muted">{texts.scanCodeLabel}: </span>
            <code className="text-lg font-semibold tracking-widest">{record.code}</code>
          </p>
          <p className="text-muted">{texts.scanWait}</p>
        </div>
      )}

      {pauseId === null && record?.stage === 'compare' && !cancelled && <p>{texts.confirming}</p>}

      {atCompare && notice && (
        <>
          <Say id={notice} />
          <div>
            <button type="button" disabled={busy} onClick={() => onCompare('again')} className={BUTTON}>
              {texts.tryAgainButton}
            </button>
          </div>
        </>
      )}

      {atCompare && !notice && (
        <>
          <p>{texts.compareLine}</p>
          <p>
            <span className="text-muted">{texts.compareCharactersLabel}: </span>
            <code className="text-lg font-semibold tracking-widest">{record.fingerprint}</code>
          </p>
          <div className="flex flex-wrap gap-3">
            <button type="button" disabled={busy} onClick={() => onCompare('match')} className={BUTTON}>
              {texts.matchButton}
            </button>
            <button type="button" disabled={busy} onClick={() => onCompare('cancel')} className={BUTTON_PLAIN}>
              {texts.cancelButton}
            </button>
          </div>
        </>
      )}
    </section>
  )
}
