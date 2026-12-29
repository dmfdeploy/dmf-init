import { useEffect, useRef, useState } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import { CaInstall, type CaCertPayload } from '../ui'
import { Disclosure } from '../shared/Disclosure'
import type { ActivePause } from '../hooks/useCreateFlow'
import type { EnrollmentRecord } from '../hooks/useEnrollment'
import { ApprovalStep, type ApprovalPauseId, type CompareAction } from './ApprovalStep'
import { fill, texts } from '../texts'
import { CheckAgain, ReconnectOffer } from '../shared/CheckAgain'

type HostsMapPayload = {
  entries: string[]
  node_ip: string
  base_domain: string
  dns_note: string
  note: string
}

type PasskeyPayload = {
  enrollment_url: string
  confirmed: number
  required: number
  hint: string
}

type WorkstationPayload = {
  ca: CaCertPayload
  hosts: HostsMapPayload
}

type ExportGatePayload = {
  message?: string
}

type ConnectStepProps = {
  activePause: ActivePause | null
  resumeBusy: boolean
  resumeError: string | null
  passkeyChecking: boolean
  passkeyStatus: string | null
  onResume: () => void
  onSetupRequestResume: (requestId: string) => void
  onVerifyPasskey: () => void
  envId: string
  runId: string
  pollPasskey: (runId: string) => Promise<{ confirmed: number; required: number } | null>
  streamError: string | null
  onCheckAgain: () => void
  bundleSafe?: boolean
  approvalRecord?: EnrollmentRecord | null
  approvalRunning?: boolean
  approvalEnrolled?: boolean
  onApprovalServiceRetry?: () => void
  onApprovalCompare?: (action: CompareAction) => void
}

const APPROVAL_PAUSES: string[] = ['approval-service-wait', 'approval-compare']

export function ConnectStep({
  activePause,
  resumeBusy,
  resumeError,
  passkeyChecking,
  passkeyStatus,
  onResume,
  onSetupRequestResume,
  onVerifyPasskey,
  runId,
  pollPasskey,
  streamError,
  onCheckAgain,
  bundleSafe,
  approvalRecord = null,
  approvalRunning = false,
  approvalEnrolled = false,
  onApprovalServiceRetry = () => {},
  onApprovalCompare = () => {},
}: ConnectStepProps) {
  const [passkeyCount, setPasskeyCount] = useState<{ confirmed: number; required: number } | null>(null)
  const [setupRequestId, setSetupRequestId] = useState('')
  const stationRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (activePause && stationRef.current) {
      stationRef.current.focus()
    }
  }, [activePause?.pause_id])

  useEffect(() => {
    if (activePause?.pause_id !== 'passkey' && activePause?.pause_id !== 'initial-passkey') return
    if (!runId) return
    let cancelled = false
    const interval = setInterval(async () => {
      const result = await pollPasskey(runId)
      if (!cancelled && result) setPasskeyCount(result)
    }, 3000)
    pollPasskey(runId).then((r) => {
      if (!cancelled && r) setPasskeyCount(r)
    })
    return () => { cancelled = true; clearInterval(interval) }
  }, [activePause?.pause_id, runId, pollPasskey])

  useEffect(() => {
    setSetupRequestId('')
  }, [activePause?.pause_id])

  function downloadCaCertificate(payload: CaCertPayload) {
    const blob = new Blob([payload.pem], { type: 'application/x-pem-file' })
    const objectUrl = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = objectUrl
    anchor.download = payload.filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 0)
  }

  function shellQuote(value: string): string {
    return `'${value.replaceAll("'", "'\\''")}'`
  }

  function hostsMapCommand(entries: string[]): string {
    return `printf '%s\\n' ${entries.map(shellQuote).join(' ')} | sudo tee -a /etc/hosts >/dev/null`
  }

  async function copyText(text: string) {
    await navigator.clipboard.writeText(text)
  }

  async function copyHostsMap(payload: HostsMapPayload) {
    await copyText(payload.entries.join('\n'))
  }

  const approvalPause = activePause && APPROVAL_PAUSES.includes(activePause.pause_id)
    ? (activePause.pause_id as ApprovalPauseId)
    : null
  const approval = (
    <ApprovalStep
      record={approvalRecord}
      pauseId={approvalPause}
      enrolled={approvalEnrolled}
      busy={resumeBusy}
      onServiceRetry={onApprovalServiceRetry}
      onCompare={onApprovalCompare}
    />
  )

  if (approvalPause || (!activePause && (approvalRunning || approvalRecord))) {
    return (
      <div className="mx-auto grid max-w-3xl gap-3">
        {approval}
        <ReconnectOffer stopped={Boolean(streamError)} onCheckAgain={onCheckAgain} />
        {resumeError && (
          <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-2.5 text-sm text-red-100">
            {resumeError}
          </div>
        )}
      </div>
    )
  }

  if (!activePause) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 py-16">
        {approvalEnrolled && approval}
        <CheckAgain stopped={Boolean(streamError)} onCheckAgain={onCheckAgain} />
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-3xl">
      {approvalEnrolled && <div className="mb-3">{approval}</div>}
      <section
        ref={stationRef}
        tabIndex={-1}
        role="region"
        aria-label={`Active station: ${activePause.title}`}
        aria-live="polite"
        className="rounded-lg border border-border bg-panel p-4"
      >
        <div className="mb-3 flex items-center justify-between gap-3 border-b border-border pb-3">
          <div>
            <p className="text-xs uppercase tracking-[0.18em] text-muted">Active station</p>
            <h2 className="mt-0.5 text-base font-semibold text-text">{activePause.title}</h2>
          </div>
          <span className="rounded-md border border-border bg-bg px-2 py-0.5 text-[11px] text-muted">
            {activePause.pause_id}
          </span>
        </div>

        {/* Station content — single column, internal scroll keeps the page
            itself viewport-fit. (A two-column grid here overlapped in the
            field; pre blocks with unbreakable lines make column layouts
            fragile.) */}
        <div className="grid max-h-[calc(100vh-16rem)] min-w-0 gap-4 overflow-y-auto pr-1">
          {/* Workstation station: CA trust + hosts mapping */}
          {activePause.pause_id === 'workstation' && (
            <div className="grid min-w-0 gap-4">
              <div className="grid min-w-0 gap-3">
                <p className="text-xs uppercase tracking-[0.18em] text-muted">1 · Trust the DMF Local CA</p>
                <CaCertStation
                  payload={(activePause.payload as unknown as WorkstationPayload).ca}
                  onDownload={downloadCaCertificate}
                />
              </div>
              <div className="grid min-w-0 gap-3 border-t border-border pt-4">
                <p className="text-xs uppercase tracking-[0.18em] text-muted">2 · Map cluster hostnames</p>
                <HostsMapStation
                  payload={(activePause.payload as unknown as WorkstationPayload).hosts}
                  onCopy={copyHostsMap}
                  onCopyCommand={async () => {
                    await copyText(
                      hostsMapCommand(
                        (activePause.payload as unknown as WorkstationPayload).hosts.entries,
                      ),
                    )
                  }}
                />
              </div>
            </div>
          )}

          {/* Passkey station */}
          {(activePause.pause_id === 'passkey' || activePause.pause_id === 'initial-passkey') && (
            <PasskeyStation
              payload={activePause.payload as PasskeyPayload}
              passkeyCount={passkeyCount}
              passkeyChecking={passkeyChecking}
              passkeyStatus={passkeyStatus}
              onVerify={onVerifyPasskey}
            />
          )}

          {activePause.pause_id === 'setup-request' && (
            <div className="grid gap-3">
              <p className="text-sm leading-6 text-muted">
                {(activePause.payload.message as string) ??
                  'Create the fixed born-inventory setup request in the DMF Console, then paste its request id here.'}
              </p>
              <label className="grid gap-1 text-sm">
                <span>Setup request id</span>
                <input
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={32}
                  value={setupRequestId}
                  onChange={(event) => setSetupRequestId(event.target.value.trim())}
                  placeholder="32 lowercase hexadecimal characters"
                  className="rounded-md border border-border bg-bg px-3 py-2 font-mono text-sm"
                />
              </label>
            </div>
          )}

          {/* Export-gate station: block resume until recovery bundle is saved */}
          {activePause.pause_id === 'checkpoint-2-export-gate' && (
            <div className="grid gap-3">
              <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3">
                <p className="text-sm font-medium text-amber-300">
                  Save your recovery bundle before continuing
                </p>
                <p className="mt-1 text-sm leading-5 text-muted">
                  {(activePause.payload as ExportGatePayload).message ??
                    'The remaining bootstrap phases are long and unattended. Download the recovery bundle from the panel below so you can recover the environment if anything goes wrong.'}
                </p>
              </div>
            </div>
          )}
        </div>

        {/* Error */}
        {resumeError && (
          <div className="mt-3 rounded-lg border border-red-500/30 bg-red-500/10 p-2.5 text-sm text-red-100">
            {resumeError}
          </div>
        )}

        {/* Continue button */}
        <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-border pt-3">
          {activePause.pause_id === 'passkey' || activePause.pause_id === 'initial-passkey' ? (
            <button
              type="button"
              onClick={onVerifyPasskey}
              disabled={passkeyChecking || resumeBusy}
              className="rounded-lg border border-accent/30 bg-accent px-4 py-2 text-sm font-semibold text-bg transition hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {passkeyChecking ? 'Checking…' : resumeBusy ? 'Continuing…' : 'Verify & Continue'}
            </button>
          ) : activePause.pause_id === 'setup-request' ? (
            <button
              type="button"
              onClick={() => onSetupRequestResume(setupRequestId)}
              disabled={resumeBusy || !/^[0-9a-f]{32}$/.test(setupRequestId)}
              className="rounded-lg border border-accent/30 bg-accent px-4 py-2 text-sm font-semibold text-bg transition hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {resumeBusy ? 'Validating request…' : 'Continue to configure'}
            </button>
          ) : (
            <button
              type="button"
              disabled={resumeBusy || (activePause.pause_id === 'checkpoint-2-export-gate' && !bundleSafe)}
              onClick={onResume}
              className="rounded-lg border border-accent/30 bg-accent px-4 py-2 text-sm font-semibold text-bg transition hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {resumeBusy ? 'Continuing…' : 'Continue'}
            </button>
          )}
          <span className="text-xs text-muted">
            {activePause.pause_id === 'passkey' || activePause.pause_id === 'initial-passkey'
              ? texts.passkeyStationNote
              : 'The bootstrap will continue once resumed.'}
          </span>
        </div>
        <div className="mt-3">
          <ReconnectLine streamError={streamError} onCheckAgain={onCheckAgain} />
        </div>
      </section>
    </div>
  )
}

// Always shown in a pause view: a missed resume event leaves the pause on screen until the stream is read again.
function ReconnectLine({ streamError, onCheckAgain }: { streamError: string | null; onCheckAgain: () => void }) {
  return (
    <div className={`flex flex-wrap items-center gap-3 text-sm ${streamError ? 'text-red-100' : 'text-muted'}`}>
      <p>{streamError ?? 'If this page stops updating, you can reconnect.'}</p>
      <button type="button" onClick={onCheckAgain} className="rounded-md border border-border bg-white/5 px-2.5 py-1 text-xs font-semibold text-text transition hover:bg-white/10">
        Reconnect
      </button>
    </div>
  )
}

// ─── Station sub-components ──────────────────────────────────────────────────

function CaCertStation({
  payload,
  onDownload,
}: {
  payload: CaCertPayload
  onDownload: (p: CaCertPayload) => void
}) {
  return (
    <div className="grid gap-3">
      <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3">
        <p className="text-sm font-medium text-amber-300">
          Required on desktop Chrome/Chromium — enrollment fails silently there.
        </p>
        <p className="mt-1 text-sm leading-5 text-muted">
          Other browsers may proceed after a warning. Install the CA to avoid trust warnings on every service.
        </p>
      </div>
      {payload.requirement_note && (
        <Disclosure summary="Learn more">
          <p className="text-sm leading-5 text-muted">{payload.requirement_note}</p>
        </Disclosure>
      )}
      {payload.present ? (
        <>
          <pre className="max-h-32 min-w-0 overflow-auto whitespace-pre-wrap break-all rounded-lg border border-border bg-bg p-2.5 text-xs leading-5 text-text">
            {payload.pem}
          </pre>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => onDownload(payload)}
              className="rounded-lg border border-accent/30 bg-accent px-3 py-1.5 text-xs font-semibold text-bg transition hover:bg-accent/90"
            >
              Download
            </button>
            <span className="text-xs text-muted">{payload.filename}</span>
          </div>
          {payload.fingerprint_sha256 && (
            <div className="min-w-0 text-xs text-muted">
              SHA-256 fingerprint
              <code className="mt-1 block break-all rounded bg-white/10 px-1.5 py-1 text-text">
                {payload.fingerprint_sha256}
              </code>
            </div>
          )}
          <CaInstall payload={payload} />
        </>
      ) : (
        <div className="rounded-lg border border-border bg-panel/60 p-3 text-sm text-muted">
          {payload.note || 'The CA certificate is not available yet.'}
        </div>
      )}
    </div>
  )
}

function HostsMapStation({
  payload,
  onCopy,
  onCopyCommand,
}: {
  payload: HostsMapPayload
  onCopy: (p: HostsMapPayload) => Promise<void>
  onCopyCommand: () => Promise<void>
}) {
  const [copied, setCopied] = useState(false)
  const [copiedCmd, setCopiedCmd] = useState(false)

  return (
    <div className="grid gap-3">
      <p className="text-sm leading-5 text-muted">{payload.note}</p>
      <div className="min-w-0 rounded-lg border border-border bg-bg p-3">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs uppercase tracking-[0.18em] text-muted">/etc/hosts entries</p>
          <button
            type="button"
            onClick={async () => {
              await onCopy(payload)
              setCopied(true)
              setTimeout(() => setCopied(false), 2000)
            }}
            className="shrink-0 rounded-md border border-border bg-white/5 px-2.5 py-1 text-[11px] font-semibold text-text transition hover:bg-white/10"
          >
            {copied ? '✓ Copied' : 'Copy'}
          </button>
        </div>
        <pre className="mt-2 max-h-24 min-w-0 overflow-auto whitespace-pre-wrap break-all rounded-md border border-border bg-panel p-2 text-[11px] leading-5 text-text">
          {payload.entries.join('\n') || 'No entries yet.'}
        </pre>
      </div>
      <div className="min-w-0 rounded-lg border border-border bg-bg p-3">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs uppercase tracking-[0.18em] text-muted">One-liner</p>
          <button
            type="button"
            onClick={async () => {
              await onCopyCommand()
              setCopiedCmd(true)
              setTimeout(() => setCopiedCmd(false), 2000)
            }}
            className="shrink-0 rounded-md border border-border bg-white/5 px-2.5 py-1 text-[11px] font-semibold text-text transition hover:bg-white/10"
          >
            {copiedCmd ? '✓ Copied' : 'Copy'}
          </button>
        </div>
        <pre className="mt-2 max-h-24 min-w-0 overflow-auto whitespace-pre-wrap break-all rounded-md border border-border bg-panel p-2 text-[11px] leading-5 text-text">
          {`printf '%s\\n' ${payload.entries.map((e) => `'${e.replaceAll("'", "'\\''")}'`).join(' ')} | sudo tee -a /etc/hosts >/dev/null`}
        </pre>
      </div>
    </div>
  )
}

function PasskeyStation({
  payload,
  passkeyCount,
  passkeyChecking: _passkeyChecking,
  passkeyStatus,
  onVerify: _onVerify,
}: {
  payload: PasskeyPayload
  passkeyCount: { confirmed: number; required: number } | null
  passkeyChecking: boolean
  passkeyStatus: string | null
  onVerify: () => void
}) {
  const displayCount = passkeyCount ?? { confirmed: payload.confirmed, required: payload.required }

  return (
    <div className="grid gap-3">
      <p className="text-sm leading-5 text-muted">{payload.hint}</p>
      {/* The count can sit at 0/1 because enrollment failed silently — call it
          out where the operator is re-checking, not only on the CA station. */}
      <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs leading-5 text-amber-300">
        {texts.passkeyChromeWarning}
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        <div className="grid gap-2 rounded-lg border border-border bg-panel/60 p-3 text-sm">
          <div className="text-muted">
            A. Open the enrollment link:{' '}
            {payload.enrollment_url ? (
              <a
                className="inline-block rounded-md border border-border bg-white/5 px-2 py-1 text-xs text-text transition hover:bg-white/8"
                href={payload.enrollment_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                {payload.enrollment_url}
              </a>
            ) : (
              <span className="text-text">
                {displayCount.confirmed >= displayCount.required
                  ? `already enrolled (${displayCount.confirmed}/${displayCount.required})`
                  : 'No enrollment URL is available yet.'}
              </span>
            )}
          </div>
          <div className="text-muted">
            B. In Console, open Create new device invitation and complete enrollment.
          </div>
        </div>
        {payload.enrollment_url && (
          <div className="flex flex-col items-center gap-2 rounded-lg border border-border bg-panel/60 p-3">
            <p className="text-xs uppercase tracking-[0.18em] text-muted">Scan to enroll on phone</p>
            <div className="rounded-md border border-border bg-white/5 p-2">
              <QRCodeSVG value={payload.enrollment_url} size={120} level="M" />
            </div>
            <p className="text-[11px] leading-4 text-muted">
              A <span className="text-text">.test</span> domain won&apos;t resolve off-network.
            </p>
          </div>
        )}
      </div>
      <div className="flex items-center gap-3">
        {passkeyStatus && (
          <span className="rounded-md border border-border bg-panel px-2 py-0.5 text-[11px] text-muted">
            {passkeyStatus}
          </span>
        )}
        <span className="text-xs text-muted" aria-live="polite">
          {fill(texts.passkeyCount, { confirmed: String(displayCount.confirmed), required: String(displayCount.required) })}
        </span>
      </div>
    </div>
  )
}
