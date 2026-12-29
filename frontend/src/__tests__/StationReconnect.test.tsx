import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from '../App'
import { texts } from '../texts'

const STEPS = ['workstation', 'approval-first-passkey', 'passkey']
const STOPPED = /Stream disconnected before completion|stopped reading updates/
const json = (body: object) => new Response(JSON.stringify(body), { status: 200 })
const ndjson = (events: object[]) => events.map((e) => JSON.stringify(e)).join('\n') + '\n'
const RUN = [{ event: 'run_start', run_id: 'r1', steps: STEPS }, { event: 'step_start', step: 'workstation' }]
const WORKSTATION = {
  event: 'pause',
  pause_id: 'workstation',
  title: 'Workstation',
  payload: {
    ca: { present: false, note: 'No CA yet.' },
    hosts: { entries: [], node_ip: '', base_domain: '', dns_note: '', note: 'No hosts yet.' },
  },
}
const EXPORT_GATE = { event: 'pause', pause_id: 'checkpoint-2-export-gate', title: 'Export gate', payload: {} }
const COMPARE_PAUSE = { event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }
const COMPARE = { stage: 'compare', link: 'https://approval.example.test/#FAKESESSION.first', code: 'ABCD2345', seconds_left: 400, notice: 'none', fingerprint: 'FAKE FAKE FAKE FAKE' }

// The server keeps its events in order. A connection at or past `head` stays open and silent while `open` is set,
// and ends with nothing while `silent` is set. `resume` is the answer to the Continue post.
function stubServer(events: object[], head: number, resume: { status: number; body: string } = { status: 200, body: '{}' }) {
  const state = { silent: true, open: false, froms: [] as number[], signals: [] as AbortSignal[], posts: 0 }
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/envs') {
      return json({ envs: [{ env_id: 'e1', profile: null, active: true, run_id: 'r1', resumable: false, failed_step_id: null, finished_at: null }] })
    }
    if (url.startsWith('/api/bootstrap/stream/')) {
      const from = Number(new URL(url, 'http://x').searchParams.get('from'))
      state.froms.push(from)
      if (state.open && from >= head) {
        return new Response(new ReadableStream<Uint8Array>({ start() {} }), { status: 200 })
      }
      const end = state.silent ? head : events.length
      return new Response(from < end ? ndjson(events.slice(from, end)) : '', { status: 200 })
    }
    if (url.startsWith('/api/bootstrap/enrollment/')) return json(COMPARE)
    if (url === '/api/bootstrap/resume') {
      state.posts += 1
      return new Response(resume.body, { status: resume.status })
    }
    return json({})
  }))
  return state
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Reconnect in the station pauses', () => {
  it('export gate, silent open stream, Continue disabled: Reconnect replays the resume and the approval view renders', async () => {
    const events = [...RUN, EXPORT_GATE, { event: 'resume' }, { event: 'step_start', step: 'approval-first-passkey' }, COMPARE_PAUSE]
    const state = stubServer(events, RUN.length + 1)
    state.open = true
    render(<App />)
    const button = await screen.findByRole('button', { name: 'Reconnect' })
    expect((button as HTMLButtonElement).disabled).toBe(false)
    expect((screen.getByRole('button', { name: 'Continue' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByText(STOPPED)).toBeNull()
    const before = state.froms.length
    state.open = false
    state.silent = false
    fireEvent.click(button)
    await screen.findByRole('button', { name: texts.matchButton })
    expect(screen.queryByRole('region', { name: /Active station/ })).toBeNull()
    expect(state.froms.slice(before)).toEqual([RUN.length + 1])
  }, 20000)

  it('workstation, Continue answers 409: the error shows and Reconnect leads on to the approval view', async () => {
    const events = [...RUN, WORKSTATION, { event: 'resume' }, { event: 'step_start', step: 'approval-first-passkey' }, COMPARE_PAUSE]
    const state = stubServer(events, RUN.length + 1, { status: 409, body: 'pause already resumed' })
    state.open = true
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Continue' }))
    await screen.findByText('pause already resumed')
    state.open = false
    state.silent = false
    fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
    await screen.findByRole('button', { name: texts.matchButton })
    expect(state.posts).toBe(1)
  }, 20000)

  it('workstation, Continue answers with an empty body: a fallback message shows', async () => {
    const state = stubServer([...RUN, WORKSTATION], RUN.length + 1, { status: 409, body: '' })
    state.open = true
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Continue' }))
    await screen.findByText('Continue failed (HTTP 409).')
  }, 20000)

  it('stream stopped in a station: the error text shows next to Reconnect', async () => {
    stubServer([...RUN, WORKSTATION], RUN.length + 1)
    render(<App />)
    const error = await screen.findByText(STOPPED, {}, { timeout: 8000 })
    expect(screen.getByRole('region', { name: /Active station/ }).contains(error)).toBe(true)
    expect(screen.getByRole('button', { name: 'Reconnect' })).toBeTruthy()
  }, 20000)
})
