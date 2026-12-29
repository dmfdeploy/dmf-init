import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from '../App'
import { clearSessionExpired, isSessionExpired } from '../shared/sessionExpiry'

const STEPS = ['workstation', 'approval-first-passkey', 'passkey']
const STOPPED = 'The installer stopped reading updates from the server.'
const QUIET = 'If this page stops updating, you can reconnect.'
const json = (body: object) => new Response(JSON.stringify(body), { status: 200 })
const ndjson = (events: object[]) => events.map((e) => JSON.stringify(e)).join('\n') + '\n'
const WAIT_PAUSE = { event: 'pause', pause_id: 'approval-service-wait', title: 'approval-service-wait', payload: {} }
const PASSKEY = { event: 'pause', pause_id: 'passkey', title: 'passkey', payload: {} }
const APPROVAL = [
  { event: 'run_start', run_id: 'r1', steps: STEPS },
  { event: 'step_start', step: 'workstation' },
  { event: 'step_start', step: 'approval-first-passkey' },
]

// After `head` events, a connection ends with nothing (`mode` stop) or never completes (`mode` hang).
function stubServer(events: object[], head: number, mode: 'stop' | 'hang' | 'open' | 'live') {
  const state = { mode, froms: [] as number[], pending: [] as ((r: Response) => void)[], signals: [] as AbortSignal[] }
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/envs') {
      return json({ envs: [{ env_id: 'e1', profile: null, active: true, run_id: 'r1', resumable: false, failed_step_id: null, finished_at: null }] })
    }
    if (url.startsWith('/api/bootstrap/stream/')) {
      const from = Number(new URL(url, 'http://x').searchParams.get('from'))
      state.froms.push(from)
      if (state.mode === 'live') return new Response(ndjson(events.slice(from)), { status: 200 })
      if (from >= head && state.mode === 'hang') return new Promise<Response>((resolve) => state.pending.push(resolve))
      if (from >= head && state.mode === 'open') {
        state.signals.push(init?.signal as AbortSignal)
        return new Response(new ReadableStream<Uint8Array>({ start() {} }), { status: 200 })
      }
      return new Response(from < head ? ndjson(events.slice(from, head)) : '', { status: 200 })
    }
    if (url.startsWith('/api/bootstrap/enrollment/')) return new Response('{"detail":"no enrollment"}', { status: 404 })
    return json({})
  }))
  return state
}

afterEach(() => {
  cleanup()
  clearSessionExpired()
  vi.unstubAllGlobals()
})

describe('reconnect during the approval flow', () => {
  it('stopped stream: the stopped line and Reconnect show, and a click replays the pause', async () => {
    const state = stubServer([...APPROVAL, WAIT_PAUSE, PASSKEY], APPROVAL.length, 'stop')
    render(<App />)
    await screen.findByText(STOPPED, {}, { timeout: 8000 })
    state.mode = 'live'
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
    await screen.findByText('Active station')
    expect(state.froms[state.froms.length - 1]).toBe(APPROVAL.length)
  }, 20000)

  it('open stream that sends nothing: Reconnect shows without a failure claim', async () => {
    const state = stubServer([...APPROVAL, WAIT_PAUSE, PASSKEY], APPROVAL.length, 'hang')
    render(<App />)
    const button = await screen.findByRole('button', { name: 'Reconnect' })
    expect(screen.getByText(QUIET)).toBeTruthy()
    expect(screen.queryByText(STOPPED)).toBeNull()
    state.mode = 'live'
    fireEvent.click(button)
    await screen.findByText('Active station')
  }, 20000)

  it('an approval pause on a live stream still offers Reconnect', async () => {
    stubServer([...APPROVAL, WAIT_PAUSE], APPROVAL.length + 1, 'live')
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Reconnect' })).toBeTruthy()
    expect(screen.queryByText(STOPPED)).toBeNull()
  })

  it('an abandoned request that answers 401 does not set the session-expired latch', async () => {
    const state = stubServer([...APPROVAL, WAIT_PAUSE, PASSKEY], APPROVAL.length, 'hang')
    render(<App />)
    const button = await screen.findByRole('button', { name: 'Reconnect' })
    await vi.waitFor(() => expect(state.pending).toHaveLength(1))
    state.mode = 'live'
    fireEvent.click(button)
    await screen.findByText('Active station')
    state.pending[0](new Response('{}', { status: 401 }))
    await new Promise((r) => setTimeout(r, 100))
    expect(isSessionExpired()).toBe(false)
    expect(screen.getByText('Active station')).toBeTruthy()
  }, 20000)

  it('an open stream that stays silent: Reconnect aborts it and opens exactly one new reader', async () => {
    const state = stubServer([...APPROVAL, WAIT_PAUSE, PASSKEY], APPROVAL.length, 'open')
    render(<App />)
    const button = await screen.findByRole('button', { name: 'Reconnect' })
    await vi.waitFor(() => expect(state.signals).toHaveLength(1))
    expect(screen.queryByText(STOPPED)).toBeNull()
    const before = state.froms.length
    state.mode = 'live'
    fireEvent.click(button)
    await screen.findByText('Active station')
    expect(state.signals[0].aborted).toBe(true)
    expect(state.froms.slice(before)).toEqual([APPROVAL.length])
  }, 20000)
})
