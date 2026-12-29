import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from '../App'
import { texts } from '../texts'

const STEPS = ['workstation', 'approval-first-passkey', 'passkey']
const FP = 'FAKE FAKE FAKE FAKE'
const LINK = 'https://approval.example.test/#FAKESESSION.first'
const STOPPED = /Stream disconnected before completion|stopped reading updates/
const json = (body: object) => new Response(JSON.stringify(body), { status: 200 })
const ndjson = (events: object[]) => events.map((e) => JSON.stringify(e)).join('\n') + '\n'
const COMPARE_PAUSE = { event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }
const RUN = [{ event: 'run_start', run_id: 'r1', steps: STEPS }, { event: 'step_start', step: 'workstation' }]
const APPROVAL = [...RUN, { event: 'step_start', step: 'approval-first-passkey' }]

// The server keeps its events in order. While `silent` is set, a connection past `head` ends with nothing.
function stubServer(events: object[], head: number, record: object) {
  const state = { silent: true, posts: [] as Record<string, unknown>[], gate: null as Promise<void> | null, open: false, froms: [] as number[], signals: [] as AbortSignal[] }
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/envs') {
      return json({ envs: [{ env_id: 'e1', profile: null, active: true, run_id: 'r1', resumable: false, failed_step_id: null, finished_at: null }] })
    }
    if (url.startsWith('/api/bootstrap/stream/')) {
      const from = Number(new URL(url, 'http://x').searchParams.get('from'))
      state.froms.push(from)
      if (state.open && from >= head) {
        state.signals.push(init?.signal as AbortSignal)
        return new Response(new ReadableStream<Uint8Array>({ start() {} }), { status: 200 })
      }
      const end = state.silent ? head : events.length
      return new Response(from < end ? ndjson(events.slice(from, end)) : '', { status: 200 })
    }
    if (url.startsWith('/api/bootstrap/enrollment/')) return json(record)
    if (url === '/api/bootstrap/resume') {
      state.posts.push(JSON.parse(String(init?.body)))
      await state.gate
      return json({})
    }
    return json({})
  }))
  return state
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const COMPARE = { stage: 'compare', link: LINK, code: 'ABCD2345', seconds_left: 400, notice: 'none', fingerprint: FP }
const WAITING = { stage: 'waiting', link: LINK, code: 'ABCD2345', seconds_left: 500, notice: 'none' }

describe('recovery of the approval screens', () => {
  it('missed pause: Reconnect replays it and the compare controls come back once', async () => {
    const state = stubServer([...APPROVAL, COMPARE_PAUSE], APPROVAL.length, COMPARE)
    render(<App />)
    await screen.findByText(STOPPED, {}, { timeout: 8000 })
    expect(screen.queryByRole('button', { name: texts.matchButton })).toBeNull()
    state.silent = false
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
    fireEvent.click(await screen.findByRole('button', { name: texts.matchButton }))
    expect(screen.getAllByRole('button', { name: texts.matchButton })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: texts.cancelButton })).toHaveLength(1)
    expect(screen.queryByText(STOPPED)).toBeNull()
    await vi.waitFor(() => expect(state.posts).toEqual([{ run_id: 'r1', pause_id: 'approval-compare', payload: { action: 'match' } }]))
  }, 20000)

  it('stopped before the approval step: the QR shows with the error and Reconnect', async () => {
    stubServer([...APPROVAL], RUN.length, WAITING)
    render(<App />)
    await screen.findByText(STOPPED, {}, { timeout: 8000 })
    expect(document.body.textContent).toContain(LINK)
    expect(screen.getByRole('button', { name: 'Reconnect' })).toBeTruthy()
  }, 20000)

  it('control: a live stream with the pause shows one set of controls', async () => {
    stubServer([...APPROVAL, COMPARE_PAUSE], APPROVAL.length + 1, COMPARE)
    render(<App />)
    await screen.findByRole('button', { name: texts.matchButton })
    expect(screen.getAllByRole('button', { name: texts.matchButton })).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: texts.cancelButton })).toHaveLength(1)
  })

  // The pause was applied, then the stream stopped. The server resumed the pause while the client waited.
  async function stoppedAtComparePause() {
    const state = stubServer([...APPROVAL, COMPARE_PAUSE, { event: 'resume' }], APPROVAL.length + 1, COMPARE)
    render(<App />)
    await screen.findByText(STOPPED, {}, { timeout: 8000 })
    await screen.findByRole('button', { name: texts.matchButton })
    return state
  }
  const noControls = () => {
    expect(screen.queryByRole('button', { name: texts.matchButton })).toBeNull()
    expect(screen.queryByRole('button', { name: texts.cancelButton })).toBeNull()
  }

  it('Reconnect while the Match post is pending: the replay clears the controls and the post is sent once', async () => {
    const state = await stoppedAtComparePause()
    let release = () => {}
    state.gate = new Promise<void>((r) => { release = r })
    state.silent = false
    fireEvent.click(screen.getByRole('button', { name: texts.matchButton }))
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
    await vi.waitFor(() => noControls())
    release()
    await vi.waitFor(() => expect(state.posts).toHaveLength(1))
    await new Promise((r) => setTimeout(r, 100))
    noControls()
    expect(state.posts).toHaveLength(1)
  }, 20000)

  it('the post answers before the replay: the controls stay gone after the replay', async () => {
    const state = await stoppedAtComparePause()
    fireEvent.click(screen.getByRole('button', { name: texts.matchButton }))
    await vi.waitFor(() => expect(state.posts).toHaveLength(1))
    state.silent = false
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
    await vi.waitFor(() => expect(vi.mocked(fetch).mock.calls.filter(([u]) => String(u).includes('from=' + (APPROVAL.length + 1))).length).toBeGreaterThan(1))
    await new Promise((r) => setTimeout(r, 100))
    noControls()
    expect(state.posts).toHaveLength(1)
  }, 20000)

  it('Cancel, then Reconnect: the replayed resume does not bring the controls back', async () => {
    const state = await stoppedAtComparePause()
    fireEvent.click(screen.getByRole('button', { name: texts.cancelButton }))
    await vi.waitFor(() => expect(state.posts).toHaveLength(1))
    expect(state.posts[0]).toEqual({ run_id: 'r1', pause_id: 'approval-compare', payload: { action: 'cancel' } })
    state.silent = false
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
    await new Promise((r) => setTimeout(r, 200))
    noControls()
    expect(state.posts).toHaveLength(1)
  }, 20000)

  it('open silent stream before the compare pause: Reconnect is there without a failure claim and opens one new reader', async () => {
    const state = stubServer([...APPROVAL, COMPARE_PAUSE], APPROVAL.length, COMPARE)
    state.open = true
    render(<App />)
    const button = await screen.findByRole('button', { name: 'Reconnect' })
    await vi.waitFor(() => expect(state.signals).toHaveLength(1))
    expect(screen.queryByText(STOPPED)).toBeNull()
    expect(screen.queryByRole('button', { name: texts.matchButton })).toBeNull()
    const before = state.froms.length
    state.open = false
    state.silent = false
    fireEvent.click(button)
    await screen.findByRole('button', { name: texts.matchButton })
    expect(state.signals[0].aborted).toBe(true)
    expect(state.froms.slice(before)).toEqual([APPROVAL.length])
  }, 20000)
})
