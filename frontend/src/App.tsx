import { useCallback, useEffect, useRef, useState } from 'react'
import { Shell, type RailSubItem } from './app/Shell'
import { SessionExpiredOverlay } from './shared/SessionExpiredOverlay'
import { flagIfUnauthorized } from './shared/sessionExpiry'
import { ConfigureStep, type OperatorForm, type SandboxForm } from './create/ConfigureStep'
import { InstallProgress, stepDisplayName } from './create/InstallProgress'
import { ConnectStep } from './create/ConnectStep'
import type { CompareAction } from './create/ApprovalStep'
import { FinishStep } from './create/FinishStep'
import { ValidateStep } from './create/ValidateStep'
import { LandingResume, ResumeError, ResumeRow, type EnvSummary } from './create/LandingResume'
import { usePackageBundle } from './shared/usePackageBundle'
import { useCreateFlow, type ActivePause } from './hooks/useCreateFlow'
import { useEventStream } from './hooks/useEventStream'
import { useEnrollment } from './hooks/useEnrollment'
import ManageView from './ManageView'
import { readNdjson } from './ndjson'
import { describeFetchError } from './shared/errors'
import { say } from './texts'

type CreateNewBackupResponse = {
  env_id: string
  backup: {
    artifact_name: string
  }
}

type StreamEvent =
  | { event: 'log'; line: string }
  | { event: 'complete'; env_id: string; render_dir: string }
  | { event: 'error'; error: string }

async function readError(response: Response): Promise<string> {
  const text = await response.text()
  try {
    const payload = JSON.parse(text) as { detail?: unknown; error?: unknown }
    if (payload.detail !== undefined) return String(payload.detail)
    if (payload.error !== undefined) return String(payload.error)
    return text || JSON.stringify(payload)
  } catch {
    return text
  }
}

async function fetchJson<T>(url: string, body: unknown): Promise<T> {
  const response = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'content-type': 'application/json',
      accept: 'application/json',
    },
    body: JSON.stringify(body),
  })
  flagIfUnauthorized(response)

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  return (await response.json()) as T
}

async function streamRender(
  payload: unknown,
  onLine: (line: string) => void,
): Promise<{ envId: string; renderDir: string }> {
  const response = await fetch('/api/render', {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'content-type': 'application/json',
      accept: 'application/x-ndjson',
    },
    body: JSON.stringify(payload),
  })
  flagIfUnauthorized(response)

  if (!response.ok) {
    throw new Error(await readError(response))
  }

  let envId = ''
  let renderDir = ''

  await readNdjson(response, (event) => {
    const streamEvent = event as Partial<StreamEvent> & { event?: string }
    if (streamEvent.event === 'log') {
      onLine((streamEvent as { line: string }).line)
    } else if (streamEvent.event === 'error') {
      throw new Error((streamEvent as { error: string }).error)
    } else if (streamEvent.event === 'complete') {
      envId = (streamEvent as { env_id: string }).env_id
      renderDir = (streamEvent as { render_dir: string }).render_dir
    }
  })

  if (!envId) {
    throw new Error('render completed without an env_id')
  }

  return { envId, renderDir }
}

export default function App() {
  const [mode, setMode] = useState<'create' | 'manage'>('create')
  const [configPage, setConfigPage] = useState(0)
  const [renderLogs, setRenderLogs] = useState<string[]>([])
  const [renderBusy, setRenderBusy] = useState(false)
  const [renderStage, setRenderStage] = useState<'idle' | 'rendering' | 'backing-up' | 'done'>('idle')
  const [renderError, setRenderError] = useState<string | null>(null)
  const [renderedEnvId, setRenderedEnvId] = useState<string | null>(null)
  const [renderPassphrase, setRenderPassphrase] = useState<string | null>(null)
  const [askPassphrase, setAskPassphrase] = useState(false)

  // Create flow hook
  const createFlow = useCreateFlow()
  const { state: createState, handleStreamEvent, startBootstrap, resumePause, verifyPasskey, pollPasskey, attachRun, retryRun, retryBusy, resumeEnv, resumeEnvBusy } = createFlow

  // Single owner of recovery-bundle state, shared by the rail/inline download
  // affordances and the finish screen (#140).
  const bundle = usePackageBundle(renderedEnvId)

  // Landing affordance (#143): rendered envs with a failed bootstrap on disk,
  // offered for resume so a GC'd / reloaded / restarted session re-enters
  // instead of dead-ending. Fetched once on mount.
  const [resumableEnvs, setResumableEnvs] = useState<EnvSummary[]>([])
  const [landingDismissed, setLandingDismissed] = useState(false)
  const idleRef = useRef(true)
  idleRef.current = !createState.runId && renderStage === 'idle'
  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const response = await fetch('/api/envs', {
          credentials: 'same-origin',
          headers: { accept: 'application/json' },
        })
        if (flagIfUnauthorized(response)) return
        if (!response.ok) return
        const data = (await response.json()) as { envs: EnvSummary[] }
        if (!cancelled) {
          setResumableEnvs(data.envs.filter((e) => e.resumable))
          // Reloaded during an install: join its run, unless this page already has one.
          const live = data.envs.filter((e) => e.run_id)
          if (live.length === 1 && idleRef.current) {
            attachRun(live[0].run_id!)
            setRenderedEnvId(live[0].env_id)
            bootstrapKickoff.current = true
          }
        }
      } catch {
        // Best-effort: a failed probe simply hides the affordance.
      }
    })()
    return () => {
      cancelled = true
    }
  }, [attachRun])

  // Stream hook for bootstrap
  // Grows on each pause of approval-compare, so the enrollment poll reads at once.
  const [compareSignal, setCompareSignal] = useState(0)
  const onStreamEvent = useCallback(
    (event: Record<string, unknown>) => {
      if (event.event === 'pause' && event.pause_id === 'approval-compare') setCompareSignal((n) => n + 1)
      handleStreamEvent(event)
    },
    [handleStreamEvent],
  )
  const { logs: bootstrapLogs, cursor, reconnectNote, streamError, checkAgain } = useEventStream({
    runId: createState.runId,
    onEvent: onStreamEvent,
  })

  const approvalRunning =
    createState.currentStep === 'approval-first-passkey' &&
    createState.stepStatuses['approval-first-passkey'] === 'running' &&
    !createState.terminal
  // The record is read for the whole live run, so the screen shows even when the stream missed the step start.
  const approvalRecord = useEnrollment(createState.runId, !!createState.runId && !createState.terminal, compareSignal)
  const approvalEnrolled = createState.stepReasons['approval-first-passkey'] === 'enrolled'

  // Map createFlow's activePause to the typed ActivePause for ConnectStep
  const activePause = createState.activePause as ActivePause | null

  async function handleSubmit(operator: OperatorForm, sandbox: SandboxForm, passphrase: string) {
    setRenderBusy(true)
    setRenderError(null)
    setRenderLogs([])
    setRenderedEnvId(null)
    bootstrapKickoff.current = false

    try {
      setRenderStage('rendering')
      await fetchJson('/api/repos/fetch', {})
      const renderResult = await streamRender(
        {
          operator: {
            username: operator.username,
            email: operator.email,
            display: operator.display,
          },
          sandbox: {
            label: sandbox.label,
            node_ip: sandbox.nodeIp,
            ansible_user: sandbox.ansibleUser,
            iface: sandbox.iface,
            ssh_private_key: sandbox.sshPrivateKey,
            network_mode: sandbox.networkMode,
          },
        },
        (line) => setRenderLogs((prev) => [...prev, line]),
      )
      setRenderedEnvId(renderResult.envId)

      setRenderStage('backing-up')
      await fetchJson<CreateNewBackupResponse>('/api/backup', {
        env_id: renderResult.envId,
        passphrase,
        passphrase_confirm: passphrase,
      })

      setRenderStage('done')
      setRenderPassphrase(passphrase)
    } catch (submitError) {
      setRenderError(describeFetchError(submitError))
      setRenderStage('idle')
    } finally {
      setRenderBusy(false)
    }
  }

  const handleStartBootstrap = useCallback(async () => {
    if (!renderedEnvId || !renderPassphrase) return
    await startBootstrap(renderedEnvId, renderPassphrase)
  }, [renderedEnvId, renderPassphrase, startBootstrap])

  const handleResumePause = useCallback(async () => {
    if (!activePause || !createState.runId) return
    if (activePause.pause_id === 'setup-request') return
    if (activePause.pause_id === 'approval-service-wait' || activePause.pause_id === 'approval-compare') return
    await resumePause(createState.runId, activePause.pause_id)
  }, [activePause, createState.runId, resumePause])

  const handleApprovalServiceRetry = useCallback(async () => {
    if (!createState.runId || activePause?.pause_id !== 'approval-service-wait') return
    await resumePause(createState.runId, 'approval-service-wait')
  }, [activePause, createState.runId, resumePause])

  const handleApprovalCompare = useCallback(
    async (action: CompareAction) => {
      if (!createState.runId || activePause?.pause_id !== 'approval-compare') return
      await resumePause(createState.runId, 'approval-compare', { action })
    },
    [activePause, createState.runId, resumePause],
  )

  const handleSetupRequestResume = useCallback(async (requestId: string) => {
    if (!createState.runId) return
    await resumePause(createState.runId, 'setup-request', { request_id: requestId })
  }, [createState.runId, resumePause])

  const handleVerifyPasskey = useCallback(async () => {
    if (!createState.runId) return
    if (activePause?.pause_id !== 'passkey' && activePause?.pause_id !== 'initial-passkey') return
    await verifyPasskey(createState.runId, activePause.pause_id)
  }, [activePause, createState.runId, verifyPasskey])

  // Auto-start bootstrap exactly ONCE per deploy. The ref latch is essential:
  // guarding on !runId alone re-fired the effect after every reducer reset and
  // produced an unbounded stream of /api/bootstrap/start 409s (field-found).
  const bootstrapKickoff = useRef(false)
  useEffect(() => {
    if (
      renderStage === 'done' &&
      renderedEnvId &&
      renderPassphrase &&
      !bootstrapKickoff.current
    ) {
      bootstrapKickoff.current = true
      void handleStartBootstrap()
    }
  }, [renderStage, renderedEnvId, renderPassphrase, handleStartBootstrap])

  // Resume an unfinished env from disk (#143). On success the stream takes over
  // and drives the install view; we record env+passphrase so downstream
  // affordances (bundle download, retry) keep working, and latch the auto-start
  // ref so the deploy effect never double-fires on top of the resumed run.
  const handleResumeEnv = useCallback(
    async (envId: string, passphrase: string) => {
      const ok = await resumeEnv(envId, passphrase)
      if (ok) {
        setRenderedEnvId(envId)
        setRenderPassphrase(passphrase)
        bootstrapKickoff.current = true
      }
    },
    [resumeEnv],
  )

  // Determine if we should show validate phase
  const [showValidate, setShowValidate] = useState(false)

  // The operator-facing phase: the moment Deploy is pressed (renderStage
  // leaves 'idle') we are INSTALLING — render+backup+bootstrap-start are all
  // one continuous install from the operator's point of view. No interstitial
  // screens, no fallback buttons between Deploy and the splash.
  // A record of the approval step turns the install view into the Connect view.
  const effectivePhase =
    renderStage !== 'idle' && createState.phase === 'configure'
      ? 'installing'
      : approvalRecord && createState.phase === 'installing'
        ? 'connect'
        : createState.phase

  // Until the bootstrap stream takes over, the splash ticker/log shows the
  // wizard render output.
  const mergedLogs = bootstrapLogs.length
    ? bootstrapLogs
    : renderLogs.map((line) => ({ step: 'render', line }))

  // Render the appropriate create phase
  function renderCreatePhase() {
    if (showValidate && effectivePhase === 'finish') {
      return (
        <ValidateStep
          envId={renderedEnvId ?? ''}
          onBack={() => setShowValidate(false)}
          bundle={bundle}
        />
      )
    }

    switch (effectivePhase) {
      case 'installing':
      case 'verifying':
        return (
          <>
          <InstallProgress
            steps={createState.steps}
            stepStatuses={createState.stepStatuses}
            currentStep={createState.currentStep}
            checkpoints={createState.checkpoints}
            logs={mergedLogs}
            cursor={cursor}
            reconnectNote={reconnectNote}
            streamError={streamError}
            onCheckAgain={checkAgain}
            terminal={
              createState.terminal
                ? createState.terminal.kind === 'complete'
                  ? { kind: 'complete', runId: createState.terminal.runId, checkpoints: createState.terminal.checkpoints }
                  : { kind: 'error', step: createState.terminal.step, error: createState.terminal.error, hint: createState.terminal.hint }
                : null
            }
            onRetry={() => {
              if (renderPassphrase) void retryRun(renderPassphrase, renderedEnvId)
              else setAskPassphrase(true)
            }}
            retryBusy={retryBusy}
          />
          {askPassphrase && !renderPassphrase && renderedEnvId && createState.terminal?.kind === 'error' ? (
            <div className="mt-4">
              <ResumeError error={createFlow.resumeError} />
              <ResumeRow
                env={{ env_id: renderedEnvId, profile: null, active: false, run_id: null, resumable: true, failed_step_id: createState.terminal.step ?? null, finished_at: null }}
                busy={retryBusy}
                onResume={async (envId, passphrase) => {
                  if (await retryRun(passphrase, envId)) setRenderPassphrase(passphrase)
                }}
              />
            </div>
          ) : null}
          </>
        )

      case 'connect':
        return (
          <ConnectStep
            activePause={activePause}
            resumeBusy={createFlow.resumeBusy}
            resumeError={createFlow.resumeError}
            passkeyChecking={createFlow.passkeyChecking}
            passkeyStatus={createFlow.passkeyStatus}
            onResume={handleResumePause}
            onSetupRequestResume={handleSetupRequestResume}
            onVerifyPasskey={handleVerifyPasskey}
            envId={renderedEnvId ?? ''}
            runId={createState.runId ?? ''}
            pollPasskey={pollPasskey}
            streamError={streamError}
            onCheckAgain={checkAgain}
            bundleSafe={Boolean(bundle.downloaded && bundle.current)}
            approvalRecord={approvalRecord}
            approvalRunning={approvalRunning}
            approvalEnrolled={approvalEnrolled}
            onApprovalServiceRetry={handleApprovalServiceRetry}
            onApprovalCompare={handleApprovalCompare}
          />
        )

      case 'finish':
        return (
          <FinishStep
            checkpoints={createState.checkpoints}
            terminal={
              createState.terminal
                ? createState.terminal.kind === 'complete'
                  ? { kind: 'complete', runId: createState.terminal.runId, checkpoints: createState.terminal.checkpoints }
                  : { kind: 'error', error: createState.terminal.error }
                : null
            }
            onRevalidate={() => setShowValidate(true)}
            bundle={bundle}
            approvalEnrolled={approvalEnrolled}
          />
        )

      default:
        return null
    }
  }

  // Sidebar sub-items for the active rail phase.
  const PAUSE_IDS = ['workstation', 'approval-first-passkey', 'passkey', 'initial-passkey', 'setup-request']
  const wizardPages = ['Identity', 'Target node', 'Security', 'Review & Deploy']
  const subItems: Record<string, RailSubItem[]> = {
    configure: wizardPages.map((label, i) => ({
      key: `cfg-${i}`,
      label,
      status: i < configPage ? 'ok' : i === configPage ? 'running' : 'pending',
    })),
    installing: createState.steps
      .filter((s) => !PAUSE_IDS.includes(s))
      .map((s) => ({
        key: s,
        label: stepDisplayName(s),
        status: createState.stepStatuses[s] ?? 'pending',
      })),
    connect: createState.steps
      .filter((s) => PAUSE_IDS.includes(s))
      .map((s) => ({
        key: s,
        label: stepDisplayName(s),
        status: createState.stepStatuses[s] ?? 'pending',
        ...(s === 'approval-first-passkey' &&
        createState.stepStatuses[s] === 'skipped' &&
        createState.stepReasons[s] === 'approval-page-missing'
          ? say('skipped')
          : {}),
      })),
  }

  return (
    <Shell
      mode={mode}
      onModeChange={setMode}
      createPhase={mode === 'create' ? effectivePhase : undefined}
      subItems={mode === 'create' ? subItems : undefined}
      envId={renderedEnvId}
      bundle={mode === 'create' ? bundle : undefined}
    >
      <SessionExpiredOverlay />
      {mode === 'create' ? (
        <>
          {/* Kept mounted (hidden) so form state survives a failed deploy. */}
          <div className={effectivePhase === 'configure' ? 'h-full' : 'hidden'}>
            {!landingDismissed && renderStage === 'idle' ? (
              <LandingResume
                envs={resumableEnvs}
                busy={resumeEnvBusy}
                error={createFlow.resumeError}
                onResume={handleResumeEnv}
                onDismiss={() => setLandingDismissed(true)}
              />
            ) : null}
            <ConfigureStep
              onSubmit={handleSubmit}
              onPageChange={setConfigPage}
              busy={renderBusy}
              error={renderError}
            />
          </div>
          {effectivePhase !== 'configure' && renderCreatePhase()}
        </>
      ) : (
        <ManageView />
      )}
    </Shell>
  )
}
