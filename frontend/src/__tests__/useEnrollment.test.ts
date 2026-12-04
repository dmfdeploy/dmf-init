import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, renderHook } from '@testing-library/react'
import { useEnrollment } from '../hooks/useEnrollment'

const RECORD = {
  stage: 'waiting',
  link: 'https://approval.example.test/#FAKESESSION.first',
  code: 'ABCD2345',
  seconds_left: 500,
  notice: 'none',
}
const OTHER = { ...RECORD, stage: 'compare', fingerprint: 'FAKE FAKE FAKE FAKE' }

let answers: (() => Response | Promise<Response>)[]
let fetchMock: ReturnType<typeof vi.fn>

const ok = (body: object) => () => new Response(JSON.stringify(body), { status: 200 })
const status = (code: number) => () => new Response('', { status: code })

beforeEach(() => {
  vi.useFakeTimers()
  answers = []
  fetchMock = vi.fn(async () => (answers.length > 1 ? answers.shift()! : answers[0])())
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

describe('useEnrollment', () => {
  it('reads the route at once', async () => {
    answers = [ok(RECORD)]
    const { result } = renderHook(() => useEnrollment('r1', true, 0))
    await tick(0)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(result.current).toEqual(RECORD)
  })

  it('reads again every 3000 ms', async () => {
    answers = [ok(RECORD)]
    renderHook(() => useEnrollment('r1', true, 0))
    await tick(0)
    await tick(2999)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await tick(1)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    await tick(3000)
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('does not read while it is not active', async () => {
    answers = [ok(RECORD)]
    const { result } = renderHook(() => useEnrollment('r1', false, 0))
    await tick(9000)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(result.current).toBeNull()
  })

  it('gives null for a 404', async () => {
    answers = [ok(RECORD), status(404)]
    const { result } = renderHook(() => useEnrollment('r1', true, 0))
    await tick(0)
    expect(result.current).toEqual(RECORD)
    await tick(3000)
    expect(result.current).toBeNull()
  })

  it('keeps the last answer when a call fails or answers another status', async () => {
    answers = [ok(RECORD), () => { throw new Error('offline') }, status(500), ok(OTHER)]
    const { result } = renderHook(() => useEnrollment('r1', true, 0))
    await tick(0)
    await tick(3000)
    expect(result.current).toEqual(RECORD)
    await tick(3000)
    expect(result.current).toEqual(RECORD)
    await tick(3000)
    expect(result.current).toEqual(OTHER)
  })

  it('sends same-origin credentials and puts the run id in the URL', async () => {
    answers = [ok(RECORD)]
    renderHook(() => useEnrollment('run-fake-1', true, 0))
    await tick(0)
    const [url, options] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/bootstrap/enrollment/run-fake-1')
    expect((options as RequestInit).credentials).toBe('same-origin')
  })

  it('reads again at once when the compare signal changes', async () => {
    answers = [ok(RECORD), ok(OTHER)]
    const { result, rerender } = renderHook(({ n }) => useEnrollment('r1', true, n), { initialProps: { n: 0 } })
    await tick(0)
    expect(result.current).toEqual(RECORD)
    rerender({ n: 1 })
    await tick(0)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(result.current).toEqual(OTHER)
  })

  it('returns no record in the render that receives a new compare signal', async () => {
    answers = [ok(RECORD), ok(OTHER)]
    const seen: (typeof RECORD | null)[] = []
    const { rerender } = renderHook(({ n }) => {
      const value = useEnrollment('r1', true, n)
      seen.push(value as typeof RECORD | null)
      return value
    }, { initialProps: { n: 0 } })
    await tick(0)
    expect(seen[seen.length - 1]).toEqual(RECORD)
    const before = seen.length
    rerender({ n: 1 })
    expect(seen[before]).toBeNull()
    await tick(0)
    expect(seen[seen.length - 1]).toEqual(OTHER)
  })

  it('stops the timer at unmount', async () => {
    answers = [ok(RECORD)]
    const { unmount } = renderHook(() => useEnrollment('r1', true, 0))
    await tick(0)
    unmount()
    await tick(9000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('gives null and stops reading after active turns false', async () => {
    answers = [ok(RECORD)]
    const { result, rerender } = renderHook(({ on }) => useEnrollment('r1', on, 0), { initialProps: { on: true } })
    await tick(0)
    expect(result.current).toEqual(RECORD)
    rerender({ on: false })
    expect(result.current).toBeNull()
    await tick(9000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    rerender({ on: true })
    await tick(0)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('drops an answer whose body arrives after active turned false', async () => {
    let finishBody: (value: object) => void = () => {}
    const lateBody = new Promise<object>((resolve) => { finishBody = resolve })
    answers = [() => ({ status: 200, ok: true, json: () => lateBody }) as unknown as Response]
    const { result, rerender } = renderHook(({ on }) => useEnrollment('r1', on, 0), { initialProps: { on: true } })
    await tick(0)
    rerender({ on: false })
    await act(async () => { finishBody(RECORD) })
    answers = [() => new Promise<Response>(() => {})]
    rerender({ on: true })
    expect(result.current).toBeNull()
  })

  it('keeps the answer out of storage and the console', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem')
    const log = vi.spyOn(console, 'log')
    answers = [ok(RECORD)]
    renderHook(() => useEnrollment('r1', true, 0))
    await tick(0)
    expect(setItem).not.toHaveBeenCalled()
    expect(log).not.toHaveBeenCalled()
  })
})
