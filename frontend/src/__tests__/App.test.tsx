import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from '../App'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const STEPS = ['pre-seed', 'configure', 'workstation', 'approval-first-passkey', 'passkey', 'verify']
const json = (body: object) => new Response(JSON.stringify(body), { status: 200 })

function stubBackend() {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  const resumable = { env_id: 'e1', profile: null, active: false, resumable: true, failed_step_id: null, finished_at: null }
  const stream = [
    { event: 'run_start', run_id: 'r1', steps: STEPS },
    { event: 'step_start', step: 'workstation' },
    { event: 'step_complete', step: 'workstation', status: 'ok' },
    { event: 'step_start', step: 'approval-first-passkey' },
    { event: 'step_complete', step: 'approval-first-passkey', status: 'skipped', reason: 'approval-page-missing' },
  ]
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/envs') return json({ envs: [resumable] })
    if (url === '/api/bootstrap/retry') return json({ run_id: 'r1' })
    if (url.startsWith('/api/bootstrap/stream/')) {
      return new Response(stream.map((e) => JSON.stringify(e)).join('\n') + '\n', { status: 200 })
    }
    return json({})
  }))
}

describe('App rail', () => {
  it('lists the skipped approval-first-passkey step under Connect once the workstation pause is done', async () => {
    stubBackend()
    render(<App />)
    fireEvent.change(await screen.findByPlaceholderText('Enter the passphrase to resume'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: /Resume from/ }))
    await screen.findByText('Workstation prep', { selector: 'li span' })
    const row = (await screen.findByText('approval-first-passkey', { selector: 'li span' })).closest('li') as HTMLElement
    await waitFor(() => expect(row.querySelector('.sr-only')?.textContent).toBe('Skipped'))
    expect(screen.getByRole('navigation', { name: 'Installation steps' }).contains(row)).toBe(true)
  })
})
