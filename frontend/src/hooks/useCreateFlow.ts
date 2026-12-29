import { useCallback, useReducer, useRef, useState } from 'react'
import { fill, texts } from '../texts'
import { describeFetchError } from '../shared/errors'
import { flagIfUnauthorized, isSessionExpired } from '../shared/sessionExpiry'

// ─── Phase model ────────────────────────────────────────────────────────────
export type CreatePhase =
  | 'configure'
  | 'installing'
  | 'connect'
  | 'verifying'
  | 'finish'
  | 'validating'

// ─── Step / event types (from bootstrap stream) ─────────────────────────────
type StepState = 'pending' | 'running' | 'ok' | 'skipped' | 'error'

type BootstrapCheckpoint = {
  n: number
  artifact_name: string
}

export type ActivePause =
  | { pause_id: 'workstation'; title: string; payload: Record<string, unknown> }
  | { pause_id: 'passkey'; title: string; payload: Record<string, unknown> }
  | { pause_id: 'initial-passkey'; title: string; payload: Record<string, unknown> }
  | { pause_id: 'setup-request'; title: string; payload: Record<string, unknown> }
  | { pause_id: 'checkpoint-2-export-gate'; title: string; payload: Record<string, unknown> }
  | { pause_id: 'approval-service-wait'; title: string; payload: Record<string, unknown> }
  | { pause_id: 'approval-compare'; title: string; payload: Record<string, unknown> }

type TerminalState =
  | { kind: 'complete'; runId: string; checkpoints: number[] }
  | { kind: 'error'; step?: string; error: string; hint?: string }

// ─── Reducer state ──────────────────────────────────────────────────────────
type CreateState = {
  phase: CreatePhase
  runId: string | null
  steps: string[]
  stepStatuses: Record<string, StepState>
  /** The reason word of a step's ending, when the stream sent one. */
  stepReasons: Record<string, string>
  currentStep: string | null
  checkpoints: BootstrapCheckpoint[]
  activePause: ActivePause | null
  /** Grows with each pause event, so a late answer can tell which pause it resumed. */
  pauseSeq: number
  terminal: TerminalState | null
}

type CreateAction =
  | { type: 'start' }
  | { type: 'run_started'; runId: string; steps: string[] }
  | { type: 'earlier'; reasons: Record<string, string> }
  | { type: 'step_start'; step: string }
  | { type: 'step_complete'; step: string; status: 'ok' | 'skipped' | 'error'; reason?: string }
  | { type: 'checkpoint'; n: number; artifact_name: string }
  | { type: 'pause'; pause: ActivePause }
  | { type: 'resume'; seq?: number }
  | { type: 'error'; step?: string; error: string; hint?: string }
  | { type: 'complete'; runId: string; checkpoints: number[] }

function determinePhase(state: CreateState): CreatePhase {
  // Complete → Finish. A terminal ERROR deliberately does NOT jump to Finish:
  // we stay in the install/verify view so InstallProgress can show the failing
  // step + last log lines (errors-as-content). FinishStep only ever shows the
  // happy "safe to delete" package, which requires verify + checkpoint #3.
  if (state.terminal?.kind === 'complete') return 'finish'
  // A terminal error with no runId (e.g. bootstrap/start failed) must still
  // land on the install view's error state — never back on Configure.
  if (state.terminal?.kind === 'error') return 'installing'

  if (!state.runId) return 'configure'

  // An active pause is unambiguously a Connect station.
  if (state.activePause) return 'connect'

  const st = state.stepStatuses
  // Pause steps emit `step_complete` after resume (orchestrate.py), so once
  // passkey is 'ok' every pause is done and we're in the verify tail.
  const passkeyDone = st['passkey'] === 'ok'
  if (passkeyDone) {
    return st['verify'] === 'ok' ? 'installing' : 'verifying'
  }

  // We're in the Connect region only once the FIRST pause (workstation) has
  // begun. Before that, the still-pending pause steps must not pull us out of
  // Install during pre-seed…configure. A sliced run has no workstation step,
  // so the running approval step starts the region too: it waits for the code.
  const workstationStarted = st['workstation'] === 'running' || st['workstation'] === 'ok'
  if (workstationStarted || st['approval-first-passkey'] === 'running') return 'connect'

  return 'installing'
}

function createReducer(state: CreateState, action: CreateAction): CreateState {
  switch (action.type) {
    case 'start':
      return {
        ...state,
        phase: 'installing',
        runId: null,
        steps: [],
        stepStatuses: {},
        stepReasons: {},
        currentStep: null,
        checkpoints: [],
        activePause: null,
        terminal: null,
      }

    case 'run_started':
      return {
        ...state,
        runId: action.runId,
        steps: action.steps,
        stepStatuses: Object.fromEntries(
          action.steps.map((s) => [s, 'pending'] as const),
        ),
        stepReasons: {},
        currentStep: null,
        activePause: null,
        terminal: null,
      }

    case 'earlier':
      return { ...state, stepReasons: { ...state.stepReasons, ...action.reasons } }

    case 'step_start':
      return {
        ...state,
        currentStep: action.step,
        stepStatuses: {
          ...state.stepStatuses,
          [action.step]: 'running',
        },
      }

    case 'step_complete':
      return {
        ...state,
        stepStatuses: {
          ...state.stepStatuses,
          [action.step]: action.status,
        },
        stepReasons: action.reason
          ? { ...state.stepReasons, [action.step]: action.reason }
          : state.stepReasons,
      }

    case 'checkpoint':
      if (state.checkpoints.some((c) => c.n === action.n)) return state
      return {
        ...state,
        checkpoints: [
          ...state.checkpoints,
          { n: action.n, artifact_name: action.artifact_name },
        ],
      }

    case 'pause':
      return {
        ...state,
        activePause: action.pause,
        pauseSeq: state.pauseSeq + 1,
      }

    case 'resume':
      // An answer to a POST names the pause it resumed. A newer pause stays.
      if (action.seq !== undefined && action.seq !== state.pauseSeq) return state
      return {
        ...state,
        activePause: null,
      }

    case 'error':
      return {
        ...state,
        terminal: { kind: 'error', step: action.step, error: action.error, hint: action.hint },
      }

    case 'complete':
      return {
        ...state,
        terminal: { kind: 'complete', runId: action.runId, checkpoints: action.checkpoints },
      }

    default:
      return state
  }
}

// ─── Hook ────────────────────────────────────────────────────────────────────
export function useCreateFlow() {
  const [state, dispatch] = useReducer(createReducer, {
    phase: 'configure',
    runId: null,
    steps: [],
    stepStatuses: {},
    stepReasons: {},
    currentStep: null,
    checkpoints: [],
    activePause: null,
    pauseSeq: 0,
    terminal: null,
  })
  const pauseSeqRef = useRef(0)
  pauseSeqRef.current = state.pauseSeq

  // Passkey polling state
  const [passkeyChecking, setPasskeyChecking] = useState(false)
  const [passkeyStatus, setPasskeyStatus] = useState<string | null>(null)
  const [resumeError, setResumeError] = useState<string | null>(null)
  const [resumeBusy, setResumeBusy] = useState(false)
  const [retryBusy, setRetryBusy] = useState(false)
  const [resumeEnvBusy, setResumeEnvBusy] = useState(false)

  const derivePhase = useCallback(
    (s: CreateState) => determinePhase(s),
    [],
  )

  const phase = derivePhase(state)

  // Stream event handler — feeds the reducer
  const handleStreamEvent = useCallback(
    (event: Record<string, unknown>) => {
      const eventType = event.event as string | undefined
      switch (eventType) {
        case 'run_start': {
          const e = event as { run_id: string; steps: string[] }
          dispatch({ type: 'run_started', runId: e.run_id, steps: e.steps })
          break
        }
        case 'earlier': {
          const e = event as { reasons: Record<string, string> }
          dispatch({ type: 'earlier', reasons: e.reasons })
          break
        }
        case 'step_start': {
          const e = event as { step: string }
          dispatch({ type: 'step_start', step: e.step })
          break
        }
        case 'step_complete': {
          const e = event as { step: string; status: 'ok' | 'skipped' | 'error'; reason?: string }
          dispatch({ type: 'step_complete', step: e.step, status: e.status, reason: e.reason })
          break
        }
        case 'checkpoint': {
          const e = event as { n: number; artifact_name: string }
          dispatch({ type: 'checkpoint', n: e.n, artifact_name: e.artifact_name })
          break
        }
        case 'pause': {
          const e = event as { pause_id: string; title: string; payload: Record<string, unknown> }
          dispatch({
            type: 'pause',
            pause: {
              pause_id: e.pause_id as ActivePause['pause_id'],
              title: e.title,
              payload: e.payload,
            },
          })
          break
        }
        case 'resume':
          dispatch({ type: 'resume' })
          break
        case 'error': {
          const e = event as { step?: string; error: string; hint?: string }
          dispatch({ type: 'error', step: e.step, error: e.error, hint: e.hint })
          break
        }
        case 'complete': {
          const e = event as { run_id: string; checkpoints: number[] }
          dispatch({ type: 'complete', runId: e.run_id, checkpoints: e.checkpoints })
          break
        }
      }
    },
    [],
  )

  // startBootstrap
  const startBootstrap = useCallback(
    async (envId: string, passphrase: string) => {
      setResumeError(null)
      dispatch({ type: 'start' })
      try {
        const response = await fetch('/api/bootstrap/start', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'content-type': 'application/json',
            accept: 'application/json',
          },
          body: JSON.stringify({
            env_id: envId,
            passphrase,
            passphrase_confirm: passphrase,
          }),
        })
        flagIfUnauthorized(response)

        if (!response.ok) {
          const text = await response.text()
          throw new Error(text)
        }

          const data = (await response.json()) as { run_id: string }
        // Update runId in state; the stream will handle the rest
        dispatch({
          type: 'run_started',
          runId: data.run_id,
          steps: [], // will be overwritten by the run_start stream event
        })
      } catch (error) {
        dispatch({
          type: 'error',
          error: error instanceof Error ? error.message : String(error),
        })
      }
    },
    // No state deps: this callback must be referentially stable, or effects
    // depending on it re-fire on every reducer change (field-found: a 'start'
    // reset re-armed the auto-start effect into a 409 request stampede).
    [],
  )

  // resumePause
  const resumePause = useCallback(
    async (runId: string, pauseId: string, pausePayload?: Record<string, unknown>) => {
      setResumeBusy(true)
      setResumeError(null)
      const seq = pauseSeqRef.current
      try {
        const response = await fetch('/api/bootstrap/resume', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ run_id: runId, pause_id: pauseId, payload: pausePayload ?? null }),
        })
        if (flagIfUnauthorized(response)) return
        // Only clear the pause locally if the server actually resumed. A 409
        // (e.g. the export gate refusing until the bundle is saved, or an
        // already-resumed pause) must surface, not silently hide the station.
        if (!response.ok) throw new Error((await response.text()) || `Continue failed (HTTP ${response.status}).`)
        dispatch({ type: 'resume', seq })
      } catch (error) {
        setResumeError(error instanceof Error ? error.message : String(error))
      } finally {
        setResumeBusy(false)
      }
    },
    [],
  )

  // verifyPasskey
  const verifyPasskey = useCallback(
    async (runId: string, pauseId: 'passkey' | 'initial-passkey' = 'passkey') => {
      setPasskeyChecking(true)
      setResumeError(null)
      try {
        const response = await fetch(`/api/bootstrap/passkey/${runId}`, {
          credentials: 'same-origin',
          headers: { accept: 'application/json' },
        })
        if (flagIfUnauthorized(response)) return
        if (!response.ok) throw new Error(await response.text())
        const payload = (await response.json()) as { confirmed: number; required: number }
        const statusText = `${payload.confirmed}/${payload.required}`
        setPasskeyStatus(statusText)
        if (payload.confirmed >= payload.required) {
          await resumePause(runId, pauseId)
          return
        }
        setResumeError(fill(texts.passkeyNotComplete, { status: statusText }))
      } catch (error) {
        setResumeError(error instanceof Error ? error.message : String(error))
      } finally {
        setPasskeyChecking(false)
      }
    },
    [resumePause],
  )

  // pollPasskey (for Connect station live count)
  const pollPasskey = useCallback(
    async (runId: string): Promise<{ confirmed: number; required: number } | null> => {
      if (isSessionExpired()) return null
      try {
        const response = await fetch(`/api/bootstrap/passkey/${runId}`, {
          credentials: 'same-origin',
          headers: { accept: 'application/json' },
        })
        if (flagIfUnauthorized(response)) return null
        if (!response.ok) return null
        return (await response.json()) as { confirmed: number; required: number }
      } catch {
        return null
      }
    },
    [],
  )

  // Join a run that is already going (a reloaded page); the stream fills the steps.
  const attachRun = useCallback((runId: string) => {
    dispatch({ type: 'run_started', runId, steps: [] })
  }, [])

  const retryRun = useCallback(
    async (passphrase: string, envId?: string | null): Promise<boolean> => {
      if (retryBusy || !state.runId) return false
      setResumeError(null)
      setRetryBusy(true)
      try {
        const response = await fetch('/api/bootstrap/retry', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'content-type': 'application/json',
            accept: 'application/json',
          },
          // Send env_id alongside run_id so the SAME-TAB retry survives a
          // run_ttl_seconds GC: once the in-memory run is gone the backend
          // falls back to the on-disk resume cursor (Path B) instead of 404ing.
          body: JSON.stringify({
            run_id: state.runId,
            env_id: envId ?? undefined,
            passphrase,
          }),
        })
        flagIfUnauthorized(response)

        if (!response.ok) {
          const text = await response.text()
          throw new Error(text)
        }

        const data = (await response.json()) as { run_id: string }
        dispatch({
          type: 'run_started',
          runId: data.run_id,
          steps: [],
        })
        return true
      } catch (error) {
        // Use non-terminal error channel so a failed/stale retry POST
        // never clobbers the run's terminal state.
        setResumeError(describeFetchError(error))
        return false
      } finally {
        setRetryBusy(false)
      }
    },
    [retryBusy, state.runId],
  )

  // resumeEnv — disk-backed resume by env_id (#143). After a GC / page reload /
  // --rm restart the in-memory run (and its run_id) is gone, but the env + its
  // persisted resume cursor survive on disk. POST retry by env_id rebuilds the
  // sliced run; the stream then drives the install view as usual. Returns true
  // on a successful spawn so the caller can record env/passphrase for downstream
  // affordances (package download, further retry).
  const resumeEnv = useCallback(
    async (envId: string, passphrase: string): Promise<boolean> => {
      if (resumeEnvBusy) return false
      setResumeError(null)
      setResumeEnvBusy(true)
      try {
        const response = await fetch('/api/bootstrap/retry', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'content-type': 'application/json',
            accept: 'application/json',
          },
          body: JSON.stringify({ env_id: envId, passphrase }),
        })
        flagIfUnauthorized(response)
        if (!response.ok) {
          throw new Error(await response.text())
        }
        const data = (await response.json()) as { run_id: string }
        dispatch({ type: 'run_started', runId: data.run_id, steps: [] })
        return true
      } catch (error) {
        // describeFetchError maps a network-level failure (container gone) to
        // operator-actionable copy instead of a bare "Load failed".
        setResumeError(describeFetchError(error))
        return false
      } finally {
        setResumeEnvBusy(false)
      }
    },
    [resumeEnvBusy],
  )

  return {
    state: { ...state, phase },
    dispatch,
    handleStreamEvent,
    startBootstrap,
    resumePause,
    verifyPasskey,
    pollPasskey,
    attachRun,
    retryRun,
    retryBusy,
    resumeEnv,
    resumeEnvBusy,
    passkeyChecking,
    passkeyStatus,
    resumeError,
    resumeBusy,
    setResumeError,
  }
}
