import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from '../App'
import { say, texts } from '../texts'

const LINK = 'https://approval.example.test/#FAKESESSION.first'
const CODE = 'ABCD2345'
const FP = 'FAKE FAKE FAKE FAKE'
const STEPS = ['pre-seed', 'workstation', 'approval-first-passkey', 'passkey', 'verify']
const WAITING = { stage: 'waiting', link: LINK, code: CODE, seconds_left: 500, notice: 'none' }
const COMPARE = { stage: 'compare', link: LINK, code: CODE, seconds_left: 400, notice: 'none', fingerprint: FP }

let hold: Promise<Response> | null
let route: { status: number; body: object }
let push: (events: object[]) => Promise<void>
let posts: { url: string; body: Record<string, unknown> }[]

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  route = { status: 404, body: { detail: 'no enrollment' } }
  hold = null
  posts = []
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  const encoder = new TextEncoder()
  let controller: ReadableStreamDefaultController<Uint8Array> | undefined
  push = async (events) => {
    await act(async () => {
      for (let i = 0; i < 100 && !controller; i++) await new Promise((r) => setTimeout(r, 10))
      controller?.enqueue(encoder.encode(events.map((e) => JSON.stringify(e)).join('\n') + '\n'))
      await new Promise((r) => setTimeout(r, 20))
    })
  }
  const resumable = { env_id: 'e1', profile: null, active: false, resumable: true, failed_step_id: null, finished_at: null }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/envs') return new Response(JSON.stringify({ envs: [resumable] }), { status: 200 })
    if (url === '/api/bootstrap/retry') return new Response(JSON.stringify({ run_id: 'r1' }), { status: 200 })
    if (url === '/api/bootstrap/resume') {
      posts.push({ url, body: JSON.parse(String(init?.body)) })
      return new Response('{}', { status: 200 })
    }
    if (url === '/api/bootstrap/enrollment/r1') return hold ?? new Response(JSON.stringify(route.body), { status: route.status })
    if (url.startsWith('/api/bootstrap/stream/')) {
      return new Response(new ReadableStream<Uint8Array>({ start: (c) => { controller = c } }), { status: 200 })
    }
    return new Response('{}', { status: 200 })
  }))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

async function startRun() {
  render(<App />)
  fireEvent.change(await screen.findByPlaceholderText('Enter the passphrase to resume'), { target: { value: 'pw' } })
  fireEvent.click(screen.getByRole('button', { name: /Resume from/ }))
  await screen.findByRole('navigation', { name: 'Installation steps' })
  await push([
    { event: 'run_start', run_id: 'r1', steps: STEPS },
    { event: 'step_start', step: 'workstation' },
    { event: 'step_complete', step: 'workstation', status: 'ok' },
    { event: 'step_start', step: 'approval-first-passkey' },
  ])
}

const poll = () => act(async () => { await vi.advanceTimersByTimeAsync(3000) })
const text = () => document.body.textContent ?? ''

describe('approval screens in App', () => {
  it('draws each screen in order and posts the answer of each button', async () => {
    await startRun()
    expect(text()).toContain(texts.starting)

    await push([{ event: 'pause', pause_id: 'approval-service-wait', title: 'approval-service-wait', payload: {} }])
    expect(text()).toContain(say('reportMissing', { button: texts.checkAgainButton }).line)
    expect(text()).not.toContain('Active station')

    fireEvent.click(screen.getByRole('button', { name: texts.checkAgainButton }))
    await push([{ event: 'resume' }])
    expect(posts).toEqual([{ url: '/api/bootstrap/resume', body: { run_id: 'r1', pause_id: 'approval-service-wait', payload: null } }])
    expect(text()).toContain(texts.starting)

    route = { status: 200, body: WAITING }
    await poll()
    expect(text()).toContain(texts.scanLine)
    expect(text()).toContain(LINK)
    expect(text()).toContain(CODE)

    route = { status: 200, body: COMPARE }
    await push([{ event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }])
    expect(text()).toContain(texts.compareLine)
    expect(text()).toContain(FP)
    expect(text()).not.toContain(CODE)

    fireEvent.click(screen.getByRole('button', { name: texts.matchButton }))
    await push([{ event: 'resume' }])
    expect(posts[1].body).toEqual({ run_id: 'r1', pause_id: 'approval-compare', payload: { action: 'match' } })
    expect(text()).toContain(texts.confirming)
  })

  it('shows the screen when the record is there and the stream missed the step start', async () => {
    render(<App />)
    fireEvent.change(await screen.findByPlaceholderText('Enter the passphrase to resume'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: /Resume from/ }))
    await screen.findByRole('navigation', { name: 'Installation steps' })
    await push([
      { event: 'run_start', run_id: 'r1', steps: STEPS },
      { event: 'step_start', step: 'workstation' },
      { event: 'step_complete', step: 'workstation', status: 'ok' },
    ])
    expect(text()).not.toContain(CODE)

    route = { status: 200, body: WAITING }
    await poll()
    expect(text()).toContain(LINK)
    expect(text()).toContain(CODE)
  })

  it('shows the screen when the stream stopped before the workstation step', async () => {
    render(<App />)
    fireEvent.change(await screen.findByPlaceholderText('Enter the passphrase to resume'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: /Resume from/ }))
    await screen.findByRole('navigation', { name: 'Installation steps' })
    await push([
      { event: 'run_start', run_id: 'r1', steps: ['pre-seed', 'configure', ...STEPS.slice(1)] },
      { event: 'step_start', step: 'configure' },
    ])
    expect(text()).not.toContain(CODE)

    route = { status: 200, body: WAITING }
    await poll()
    expect(text()).toContain(LINK)
    expect(text()).toContain(CODE)
  })

  it('posts cancel and again as the payload of the compare pause', async () => {
    await startRun()
    route = { status: 200, body: { ...COMPARE, notice: 'no-answer' } }
    await push([{ event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }])
    expect(text()).toContain(say('noAnswerAtConfirm').line)
    fireEvent.click(screen.getByRole('button', { name: texts.tryAgainButton }))
    expect(posts[0].body.payload).toEqual({ action: 'again' })
    await push([{ event: 'resume' }, { event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }])
    route = { status: 200, body: COMPARE }
    await push([{ event: 'resume' }, { event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }])
    fireEvent.click(screen.getByRole('button', { name: texts.cancelButton }))
    expect(posts[1].body.payload).toEqual({ action: 'cancel' })
  })

  it('offers no match or cancel from the old record when a new compare pause arrives', async () => {
    const PAUSE = { event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }
    await startRun()
    route = { status: 200, body: COMPARE }
    await push([PAUSE])
    expect(screen.getByRole('button', { name: texts.matchButton })).toBeTruthy()
    hold = new Promise<Response>(() => {})
    await push([{ event: 'resume' }, PAUSE])
    expect(screen.queryByRole('button', { name: texts.matchButton })).toBeNull()
    expect(screen.queryByRole('button', { name: texts.cancelButton })).toBeNull()
  })

  it.each([
    ['rejects', () => Promise.reject(new Error('FAKE DOWN'))],
    ['answers 500', () => Promise.resolve(new Response('FAKE', { status: 500 }))],
  ])('offers no match or cancel when the fresh read %s', async (_name, answer) => {
    const PAUSE = { event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }
    await startRun()
    route = { status: 200, body: COMPARE }
    await push([PAUSE])
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>
    const original = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url === '/api/bootstrap/enrollment/r1' ? answer() : original(url, init),
    )
    await push([{ event: 'resume' }, PAUSE])
    await poll()
    expect(screen.queryByRole('button', { name: texts.matchButton })).toBeNull()
    expect(screen.queryByRole('button', { name: texts.cancelButton })).toBeNull()
  })

  it('shows the I3 line above the next pause once the step enrolled', async () => {
    await startRun()
    route = { status: 200, body: COMPARE }
    await push([{ event: 'pause', pause_id: 'approval-compare', title: 'approval-compare', payload: {} }])
    route = { status: 404, body: {} }
    await push([
      { event: 'resume' },
      { event: 'step_complete', step: 'approval-first-passkey', status: 'ok', reason: 'enrolled' },
      { event: 'pause', pause_id: 'passkey', title: 'Passkey', payload: { enrollment_url: '', confirmed: 0, required: 1, hint: 'FAKE HINT' } },
    ])
    expect(text()).toContain(texts.enrolled)
    expect(text()).toContain('FAKE HINT')
    expect(text()).not.toContain(FP)
  })

  it('stops reading the route after the run ends', async () => {
    await startRun()
    await push([{ event: 'error', step: 'approval-first-passkey', error: 'cancelled' }])
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>
    const reads = () => fetchMock.mock.calls.filter(([u]) => String(u).startsWith('/api/bootstrap/enrollment/')).length
    const before = reads()
    await poll()
    expect(reads()).toBe(before)
  })

  it('shows the refusal of a resume in the red box and keeps the screen', async () => {
    await startRun()
    await push([{ event: 'pause', pause_id: 'approval-service-wait', title: 'approval-service-wait', payload: {} }])
    ;(fetch as unknown as ReturnType<typeof vi.fn>).mockImplementation(async (url: string) =>
      url === '/api/bootstrap/resume' ? new Response('FAKE REFUSAL', { status: 409 }) : new Response('{}', { status: 200 }),
    )
    fireEvent.click(screen.getByRole('button', { name: texts.checkAgainButton }))
    await push([])
    expect(text()).toContain('FAKE REFUSAL')
    expect(text()).toContain(say('reportMissing', { button: texts.checkAgainButton }).line)
  })

  it('keeps no answer of the route in storage', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem')
    await startRun()
    route = { status: 200, body: WAITING }
    await poll()
    expect(text()).toContain(CODE)
    expect(setItem).not.toHaveBeenCalled()
  })

  it('draws the older pauses as before, with the station heading and the Continue button', async () => {
    await startRun()
    await push([{ event: 'pause', pause_id: 'setup-request', title: 'Setup', payload: { message: 'FAKE MESSAGE' } }])
    expect(text()).toContain('Active station')
    expect(text()).toContain('FAKE MESSAGE')
    expect(text()).not.toContain(texts.stepTitle)
    await push([{ event: 'resume' }, { event: 'pause', pause_id: 'checkpoint-2-export-gate', title: 'Gate', payload: {} }])
    expect(text()).toContain('Active station')
    expect(screen.getByRole('button', { name: 'Continue' })).toBeTruthy()
  })

  describe('the warning on the finish screen after a retry of a later step', () => {
    const TAIL = ['verify', 'checkpoint-3']
    const warning = () => say('warning').line

    async function failVerify(word: string) {
      await startRun()
      await push([
        { event: 'step_complete', step: 'approval-first-passkey', status: word === 'enrolled' ? 'ok' : 'skipped', reason: word },
        { event: 'step_start', step: 'verify' },
        { event: 'step_complete', step: 'verify', status: 'error' },
        { event: 'error', step: 'verify', error: 'command exited 1' },
      ])
    }

    const finish = (earlier: object[]) => push([
      { event: 'run_start', run_id: 'r1', steps: TAIL },
      ...earlier,
      { event: 'step_complete', step: 'verify', status: 'ok' },
      { event: 'step_complete', step: 'checkpoint-3', status: 'ok' },
      { event: 'complete', run_id: 'r1', checkpoints: [2, 3] },
    ])

    it('shows the warning when a retry in the same page of a later step completes and the earlier event holds enrolled (row 5)', async () => {
      await failVerify('enrolled')
      fireEvent.click(screen.getByRole('button', { name: /^Retry/ }))
      await push([])
      await finish([{ event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } }])
      expect(text()).toContain(warning())
    })

    it('shows the warning when a resume by env id of a later step completes and the earlier event holds enrolled (row 7)', async () => {
      render(<App />)
      fireEvent.change(await screen.findByPlaceholderText('Enter the passphrase to resume'), { target: { value: 'pw' } })
      fireEvent.click(screen.getByRole('button', { name: /Resume from/ }))
      await screen.findByRole('navigation', { name: 'Installation steps' })
      await finish([{ event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } }])
      expect(text()).toContain(warning())
    })

    it('shows no warning when a retry completes and the run sent no earlier event', async () => {
      await failVerify('enrolled')
      fireEvent.click(screen.getByRole('button', { name: /^Retry/ }))
      await push([])
      await finish([])
      expect(text()).not.toContain(warning())
    })

    it('shows no warning when the earlier event holds approval-page-missing (row 5b)', async () => {
      await failVerify('approval-page-missing')
      fireEvent.click(screen.getByRole('button', { name: /^Retry/ }))
      await push([])
      await finish([{ event: 'earlier', reasons: { 'approval-first-passkey': 'approval-page-missing' } }])
      expect(text()).not.toContain(warning())
    })

    it('shows the I3 line again above the pause passkey of the retry run (rule 77)', async () => {
      await failVerify('enrolled')
      fireEvent.click(screen.getByRole('button', { name: /^Retry/ }))
      await push([])
      await push([
        { event: 'run_start', run_id: 'r1', steps: ['passkey', 'verify'] },
        { event: 'earlier', reasons: { 'approval-first-passkey': 'enrolled' } },
        { event: 'step_start', step: 'passkey' },
        { event: 'pause', pause_id: 'passkey', title: 'Passkey', payload: { enrollment_url: '', confirmed: 0, required: 1, hint: 'FAKE HINT' } },
      ])
      expect(text()).toContain(texts.enrolled)
    })

    it('keeps the page and shows no warning when the server refuses the retry (row 12)', async () => {
      await failVerify('enrolled')
      const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>
      const original = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>
      fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
        url === '/api/bootstrap/retry' ? new Response('FAKE REFUSAL', { status: 409 }) : original(url, init),
      )
      fireEvent.click(screen.getByRole('button', { name: /^Retry/ }))
      await push([])
      expect(text()).toContain('FAKE REFUSAL')
      expect(screen.getByRole('button', { name: /^Retry/ })).toBeTruthy()
      expect(text()).not.toContain(warning())
    })
  })

  describe('a run that starts without the workstation step', () => {
    const SLICE = ['approval-first-passkey', 'passkey', 'verify']
    const SLICE_B = ['setup-request', 'approval-first-passkey', 'passkey', 'verify']

    async function failApproval() {
      await startRun()
      await push([{ event: 'step_complete', step: 'approval-first-passkey', status: 'error', reason: 'cancelled' }])
      await push([{ event: 'error', step: 'approval-first-passkey', error: 'cancelled' }])
    }

    it('shows the code when a retry of the approval step starts the run (rows 2 and 3)', async () => {
      await failApproval()
      fireEvent.click(screen.getByRole('button', { name: /^Retry/ }))
      await push([])
      await push([
        { event: 'run_start', run_id: 'r1', steps: SLICE },
        { event: 'step_start', step: 'approval-first-passkey' },
      ])
      route = { status: 200, body: WAITING }
      await poll()
      expect(text()).toContain(texts.scanLine)
      expect(text()).toContain(CODE)
    })

    it('shows the code when a retry between the pause and the approval step reaches it (row 5)', async () => {
      await failApproval()
      fireEvent.click(screen.getByRole('button', { name: /^Retry/ }))
      await push([])
      await push([
        { event: 'run_start', run_id: 'r1', steps: SLICE_B },
        { event: 'step_start', step: 'setup-request' },
      ])
      expect(screen.queryByRole('navigation', { name: 'Installation steps' })).toBeTruthy()
      expect(text()).not.toContain(texts.starting)
      await push([
        { event: 'step_complete', step: 'setup-request', status: 'ok' },
        { event: 'step_start', step: 'approval-first-passkey' },
      ])
      route = { status: 200, body: WAITING }
      await poll()
      expect(text()).toContain(texts.scanLine)
      expect(text()).toContain(CODE)
    })

    it('shows the code when a resume by env id starts at the approval step (row 15)', async () => {
      render(<App />)
      fireEvent.change(await screen.findByPlaceholderText('Enter the passphrase to resume'), { target: { value: 'pw' } })
      fireEvent.click(screen.getByRole('button', { name: /Resume from/ }))
      await screen.findByRole('navigation', { name: 'Installation steps' })
      await push([
        { event: 'run_start', run_id: 'r1', steps: SLICE },
        { event: 'step_start', step: 'approval-first-passkey' },
      ])
      route = { status: 200, body: WAITING }
      await poll()
      expect(text()).toContain(texts.scanLine)
      expect(text()).toContain(CODE)
    })

    it('shows the install view with its Retry button, not the active station, when the approval step ends in an error', async () => {
      await failApproval()
      expect(text()).not.toContain('Active station')
      expect(screen.getByRole('button', { name: /^Retry/ })).toBeTruthy()
    })
  })
})

describe('sign-in passkey texts in App', () => {
  const PAYLOAD = { enrollment_url: '', confirmed: 0, required: 1, hint: 'FAKE HINT' }

  function answerPasskeyReads(confirmed: number, required: number) {
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>
    const original = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url === '/api/bootstrap/passkey/r1' ? new Response(JSON.stringify({ confirmed, required }), { status: 200 }) : original(url, init),
    )
  }

  async function openPasskeyPause(pauseId: 'passkey' | 'initial-passkey') {
    answerPasskeyReads(0, 1)
    await startRun()
    await push([
      { event: 'step_complete', step: 'approval-first-passkey', status: 'ok', reason: 'enrolled' },
      { event: 'pause', pause_id: pauseId, title: 'FAKE TITLE', payload: PAYLOAD },
    ])
  }

  it.each(['passkey', 'initial-passkey'] as const)('shows the warning, the filled count and the note on the %s station', async (pauseId) => {
    await openPasskeyPause(pauseId)
    expect(text()).toContain(texts.passkeyChromeWarning)
    expect(text()).toContain('Sign-in passkeys confirmed: 0/1')
    expect(text()).toContain(texts.passkeyStationNote)
  })

  it('shows the not-complete message with the count after Verify & Continue finds too few', async () => {
    await openPasskeyPause('passkey')
    fireEvent.click(screen.getByRole('button', { name: 'Verify & Continue' }))
    await push([])
    expect(text()).toContain("Sign-in passkey enrollment isn't complete yet (0/1).")
    expect(posts).toEqual([])
  })
})
