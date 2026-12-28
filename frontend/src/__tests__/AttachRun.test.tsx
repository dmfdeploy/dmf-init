import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from '../App'
import { texts } from '../texts'

const STEPS = ['pre-seed', 'workstation', 'approval-first-passkey', 'passkey', 'verify']
const PASS_HINT = 'Enter the passphrase to resume'
const json = (body: object, status = 200) => new Response(JSON.stringify(body), { status })
const env = (id: string, run_id: string | null, extra: object = {}) => ({
  env_id: id, profile: null, active: run_id !== null, run_id, resumable: false, failed_step_id: null, finished_at: null, ...extra,
})

let calls: { url: string; body: Record<string, unknown> | null }[]
let envsAnswer: Promise<Response>
let retryAnswer: Response | null
let stream: object[]

function stubBackend(envs: object[] | Promise<Response>) {
  calls = []
  retryAnswer = null
  envsAnswer = envs instanceof Promise ? envs : Promise.resolve(json({ envs }))
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null })
    if (url === '/api/envs') return envsAnswer
    if (url.startsWith('/api/bootstrap/enrollment/')) return json({ detail: 'no enrollment' }, 404)
    if (url === '/api/repos/fetch') return new Promise<Response>(() => {})
    if (url === '/api/bootstrap/retry') return retryAnswer ?? json({ run_id: 'r2' })
    if (url.startsWith('/api/bootstrap/stream/')) {
      return new Response(stream.map((e) => JSON.stringify(e)).join('\n') + '\n', { status: 200 })
    }
    return json({})
  }))
}

beforeEach(() => {
  stream = [{ event: 'run_start', run_id: 'r1', steps: STEPS }]
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const streamCalls = () => calls.filter((c) => c.url.startsWith('/api/bootstrap/stream/'))
// The configure form stays mounted but hidden while another view shows.
const configureShown = () => !screen.getByText('Operator identity').closest('.hidden')

describe('a reloaded page joins a running install', () => {
  it('shows the install view during a running step', async () => {
    stream.push({ event: 'step_start', step: 'pre-seed' })
    stubBackend([env('e1', 'r1')])
    render(<App />)
    await waitFor(() => expect(streamCalls()).toHaveLength(1))
    expect(streamCalls()[0].url).toContain('/api/bootstrap/stream/r1')
    await waitFor(() => expect(configureShown()).toBe(false))
  })

  it('shows the station again at an older pause', async () => {
    stream.push(
      { event: 'step_start', step: 'passkey' },
      { event: 'pause', pause_id: 'passkey', title: 'passkey', payload: {} },
    )
    stubBackend([env('e1', 'r1')])
    render(<App />)
    await screen.findByText('Active station')
  })

  it('shows the approval screen at the approval step', async () => {
    stream.push(
      { event: 'step_start', step: 'workstation' },
      { event: 'step_complete', step: 'workstation', status: 'ok' },
      { event: 'step_start', step: 'approval-first-passkey' },
    )
    stubBackend([env('e1', 'r1')])
    render(<App />)
    await screen.findByText(texts.starting)
  })

  it('attaches none when two installs are active', async () => {
    stubBackend([env('e1', 'r1'), env('e2', 'r2')])
    render(<App />)
    await waitFor(() => expect(calls.some((c) => c.url === '/api/envs')).toBe(true))
    await new Promise((r) => setTimeout(r, 50))
    expect(streamCalls()).toHaveLength(0)
    expect(configureShown()).toBe(true)
  })

  it('keeps the configure form and the resume offer for an entry without a run id', async () => {
    stubBackend([env('e1', null, { resumable: true, failed_step_id: 'pre-seed' })])
    render(<App />)
    await screen.findByPlaceholderText(PASS_HINT)
    expect(streamCalls()).toHaveLength(0)
    expect(configureShown()).toBe(true)
  })

  it('attaches nothing when the answer arrives after a deploy started', async () => {
    let answer!: (r: Response) => void
    stubBackend(new Promise<Response>((resolve) => { answer = resolve }))
    render(<App />)
    const fill = (label: string, value: string) =>
      fireEvent.change(screen.getByLabelText(new RegExp(`^${label}`)), { target: { value } })
    const next = () => fireEvent.click(screen.getByRole('button', { name: /^Next/ }))
    next()
    fill('Node IP', '203.0.113.5')
    fill('Ansible user', 'root')
    fill('Interface', 'eth0')
    fill('SSH private key', 'key')
    next()
    fill('Passphrase', 'pw')
    fill('Repeat passphrase', 'pw')
    next()
    fireEvent.click(await screen.findByRole('button', { name: /Deploy/ }))
    await waitFor(() => expect(calls.some((c) => c.url === '/api/repos/fetch')).toBe(true))
    answer(json({ envs: [env('e1', 'r1')] }))
    await new Promise((r) => setTimeout(r, 50))
    expect(streamCalls()).toHaveLength(0)
  })
})

describe('Retry on an attached run without a passphrase', () => {
  beforeEach(() => {
    stream.push(
      { event: 'step_start', step: 'pre-seed' },
      { event: 'error', step: 'pre-seed', error: 'boom' },
    )
  })

  async function openStopCard() {
    stubBackend([env('e1', 'r1')])
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /^Retry/ }))
    fireEvent.change(await screen.findByPlaceholderText(PASS_HINT), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: /^Resume from/ }))
  }

  it('asks for the passphrase after Retry and posts run id, env id and passphrase', async () => {
    await openStopCard()
    await waitFor(() => expect(calls.some((c) => c.url === '/api/bootstrap/retry')).toBe(true))
    expect(calls.find((c) => c.url === '/api/bootstrap/retry')?.body).toEqual({ run_id: 'r1', env_id: 'e1', passphrase: 'pw' })
    expect(streamCalls()[0].url).toContain('/api/bootstrap/stream/r1')
  })

  it('shows a refusal in place and keeps the form', async () => {
    stubBackend([env('e1', 'r1')])
    retryAnswer = new Response('wrong passphrase', { status: 409 })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: /^Retry/ }))
    fireEvent.change(await screen.findByPlaceholderText(PASS_HINT), { target: { value: 'bad' } })
    fireEvent.click(screen.getByRole('button', { name: /^Resume from/ }))
    await screen.findByText(/Couldn't resume that environment\./)
    expect(screen.getByPlaceholderText(PASS_HINT)).toBeTruthy()
    expect(screen.getByRole('button', { name: /^Retry/ })).toBeTruthy()
  })
})
