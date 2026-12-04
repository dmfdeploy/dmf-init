import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, renderHook } from '@testing-library/react'
import { useCreateFlow } from '../hooks/useCreateFlow'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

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

  it('keeps the endings of an earlier event that arrives after run_start resets the reasons', () => {
    const { hook, send } = flowWithRun()
    send({ event: 'run_start', run_id: 'r2', steps: ['verify'] })
    send({ event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } })
    expect(hook.result.current.state.stepReasons).toEqual({ 'approval-first-passkey': 'enrolled' })
  })

  it('merges an earlier event with the step_complete reasons of the same run', () => {
    const { hook, send } = flowWithRun()
    send({ event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } })
    send({ event: 'step_complete', step: 'passkey', status: 'error', reason: 'record-ended' })
    expect(hook.result.current.state.stepReasons).toEqual({
      'approval-first-passkey': 'enrolled',
      passkey: 'record-ended',
    })
  })

  it('changes no step status and sets no terminal for an earlier event', () => {
    const { hook, send } = flowWithRun()
    const before = hook.result.current.state.stepStatuses
    send({ event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } })
    expect(hook.result.current.state.stepStatuses).toEqual(before)
    expect(hook.result.current.state.terminal).toBeNull()
  })

  it('keeps the endings of an earlier event over later events of the same run and a re-sent earlier event', () => {
    const { hook, send } = flowWithRun()
    const earlier = { event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } }
    send(earlier)
    send({ event: 'step_start', step: 'passkey' })
    send(earlier)
    expect(hook.result.current.state.stepReasons).toEqual({ 'approval-first-passkey': 'enrolled' })
  })

  it('keeps the endings when the server refuses a retry', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('FAKE REFUSAL', { status: 409 })))
    const { hook, send } = flowWithRun()
    send({ event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } })
    await act(async () => { await hook.result.current.retryRun('pw', 'e1') })
    expect(hook.result.current.state.runId).toBe('r1')
    expect(hook.result.current.state.stepReasons).toEqual({ 'approval-first-passkey': 'enrolled' })
  })

  it.each(['approval-service-wait', 'approval-compare', 'workstation'])('a pause event with the id %s sets activePause with that id', (id) => {
    const { hook, send } = flowWithRun()
    send({ event: 'pause', pause_id: id, title: id, payload: {} })
    expect(hook.result.current.state.activePause?.pause_id).toBe(id)
  })

  // The POST for a pause answers after the stream has delivered the next pause.
  async function answerAfterNextPause(firstId: string, nextId: string) {
    let answer: (r: Response) => void = () => {}
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((resolve) => { answer = resolve })))
    const { hook, send } = flowWithRun()
    send({ event: 'pause', pause_id: firstId, title: firstId, payload: {} })
    let done: Promise<void> = Promise.resolve()
    act(() => { done = hook.result.current.resumePause('r1', firstId) })
    if (nextId) send({ event: 'pause', pause_id: nextId, title: nextId, payload: {} })
    await act(async () => {
      answer(new Response('{}', { status: 200 }))
      await done
    })
    return hook
  }

  it.each(['approval-service-wait', 'approval-compare'])('keeps a new %s pause when the answer for the one before it comes late', async (id) => {
    const hook = await answerAfterNextPause(id, id)
    expect(hook.result.current.state.activePause?.pause_id).toBe(id)
  })

  it.each(['passkey', 'workstation'])('clears the %s pause when its answer is ok and no new pause came', async (id) => {
    const hook = await answerAfterNextPause(id, '')
    expect(hook.result.current.state.activePause).toBeNull()
  })
})
