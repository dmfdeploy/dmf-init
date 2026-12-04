import { afterEach, describe, expect, it } from 'vitest'
import { act, cleanup, renderHook } from '@testing-library/react'
import { useCreateFlow } from '../hooks/useCreateFlow'

afterEach(cleanup)

function flowWithRun() {
  const hook = renderHook(() => useCreateFlow())
  const send = (event: Record<string, unknown>) => act(() => hook.result.current.handleStreamEvent(event))
  send({ event: 'run_start', run_id: 'r1', steps: ['workstation', 'approval-first-passkey', 'passkey'] })
  return { hook, send }
}

describe('useCreateFlow', () => {
  it('keeps the reason of a step_complete that has one', () => {
    const { hook, send } = flowWithRun()
    send({ event: 'step_complete', step: 'approval-first-passkey', status: 'error', reason: 'record-ended' })
    expect(hook.result.current.state.stepReasons).toEqual({ 'approval-first-passkey': 'record-ended' })
  })

  it('leaves stepReasons as it was for a step_complete with no reason', () => {
    const { hook, send } = flowWithRun()
    send({ event: 'step_complete', step: 'workstation', status: 'ok' })
    expect(hook.result.current.state.stepReasons).toEqual({})
    expect(hook.result.current.state.stepStatuses.workstation).toBe('ok')
  })

  it('drops the reasons of an earlier run when a new run starts', () => {
    const { hook, send } = flowWithRun()
    send({ event: 'step_complete', step: 'approval-first-passkey', status: 'skipped', reason: 'approval-page-missing' })
    send({ event: 'run_start', run_id: 'r2', steps: ['workstation'] })
    expect(hook.result.current.state.stepReasons).toEqual({})
  })

  it.each(['approval-service-wait', 'approval-compare', 'workstation'])('a pause event with the id %s sets activePause with that id', (id) => {
    const { hook, send } = flowWithRun()
    send({ event: 'pause', pause_id: id, title: id, payload: {} })
    expect(hook.result.current.state.activePause?.pause_id).toBe(id)
  })
})
