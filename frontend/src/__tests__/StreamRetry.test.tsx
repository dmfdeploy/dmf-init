import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import App from '../App'

const STEPS = ['workstation', 'passkey']
const json = (body: object) => new Response(JSON.stringify(body), { status: 200 })
const ndjson = (events: object[]) => events.map((e) => JSON.stringify(e)).join('\n') + '\n'
const pause = { event: 'pause', pause_id: 'passkey', title: 'passkey', payload: {} }
const STOPPED = 'The installer stopped reading updates from the server.'
const logs = (n: number) => Array.from({ length: n }, (_, i) => ({ event: 'log', step: 'workstation', line: `l${i}` }))

// The server keeps events in order. Each connection returns the events from `from`
// up to the next `cut` and then ends cleanly, like a connection that dropped.
function stubServer(events: object[], cuts: number[]) {
  const froms: number[] = []
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/envs') {
      return json({ envs: [{ env_id: 'e1', profile: null, active: true, run_id: 'r1', resumable: false, failed_step_id: null, finished_at: null }] })
    }
    if (url.startsWith('/api/bootstrap/stream/')) {
      const from = Number(new URL(url, 'http://x').searchParams.get('from'))
      froms.push(from)
      const end = cuts.find((c) => c > from) ?? events.length
      return new Response(ndjson(events.slice(from, end)), { status: 200 })
    }
    if (url.startsWith('/api/bootstrap/enrollment/')) {
      // The real server answers 404 while the run holds no approval record.
      return new Response('{"detail":"no enrollment"}', { status: 404 })
    }
    return json({})
  }))
  return froms
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('the stream read', () => {
  it('reaches the pause after more than five drops spread over a run', async () => {
    const events = [{ event: 'run_start', run_id: 'r1', steps: STEPS }, ...logs(12), pause]
    const froms = stubServer(events, [3, 5, 7, 9, 11, 13])
    render(<App />)
    await screen.findByText('Active station', {}, { timeout: 8000 })
    expect(froms.length).toBeGreaterThan(6)
  }, 15000)

  // `head` leaves the page in the view under test, then every later connection sends nothing.
  for (const [view, head] of [
    ['install view', [{ event: 'step_start', step: 'workstation' }]],
    ['connect view', [{ event: 'step_start', step: 'workstation' }, pause, { event: 'resume' }]],
  ] as const) {
    it(`${view}: stops with a line and Check again, and a click reads on from the cursor`, async () => {
      const events = [{ event: 'run_start', run_id: 'r1', steps: STEPS }, ...head, ...logs(2), pause]
      const froms = stubServer(events, [1 + head.length])
      const served = vi.mocked(fetch).getMockImplementation()!
      let silent = true
      vi.mocked(fetch).mockImplementation(async (url, init) => {
        if (String(url).startsWith('/api/bootstrap/stream/') && froms.length >= 1 && silent) {
          froms.push(Number(new URL(String(url), 'http://x').searchParams.get('from')))
          return new Response('', { status: 200 })
        }
        return served(url, init)
      })
      render(<App />)
      await screen.findByText(STOPPED, {}, { timeout: 8000 })
      expect(screen.queryByText('Waiting for operator pauses…')).toBeNull()
      const before = froms.length
      silent = false
      fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
      await screen.findByText('Active station')
      expect(froms[before]).toBe(1 + head.length)
      expect(screen.queryByText(STOPPED)).toBeNull()
    }, 20000)
  }

  // A page whose read never completes sets no stream error, so the button must already be there.
  for (const [view, head] of [
    ['install view', [{ event: 'step_start', step: 'workstation' }]],
    ['connect view', [{ event: 'step_start', step: 'workstation' }, pause, { event: 'resume' }]],
  ] as const) {
    it(`${view}: Check again shows while the read is live, and a click reads on from the cursor`, async () => {
      const events = [{ event: 'run_start', run_id: 'r1', steps: STEPS }, ...head, ...logs(2), pause]
      const froms = stubServer(events, [1 + head.length])
      const served = vi.mocked(fetch).getMockImplementation()!
      let hang = true
      vi.mocked(fetch).mockImplementation(async (url, init) => {
        if (String(url).startsWith('/api/bootstrap/stream/') && froms.length >= 1 && hang) {
          froms.push(Number(new URL(String(url), 'http://x').searchParams.get('from')))
          return new Promise<Response>(() => {})
        }
        return served(url, init)
      })
      render(<App />)
      const button = await screen.findByRole('button', { name: 'Check again' })
      expect(screen.queryByText(STOPPED)).toBeNull()
      const before = froms.length
      hang = false
      fireEvent.click(button)
      await screen.findByText('Active station')
      expect(froms[before]).toBe(1 + head.length)
    }, 20000)
  }
})
