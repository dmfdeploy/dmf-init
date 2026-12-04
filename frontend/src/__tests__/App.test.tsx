import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import App from '../App'
import { texts } from '../texts'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const STEPS = ['pre-seed', 'configure', 'workstation', 'approval-first-passkey', 'passkey', 'verify']
const json = (body: object) => new Response(JSON.stringify(body), { status: 200 })

function stubBackend(reason = 'approval-page-missing') {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  const resumable = { env_id: 'e1', profile: null, active: false, resumable: true, failed_step_id: null, finished_at: null }
  const stream = [
    { event: 'run_start', run_id: 'r1', steps: STEPS },
    { event: 'step_start', step: 'workstation' },
    { event: 'step_complete', step: 'workstation', status: 'ok' },
    { event: 'step_start', step: 'approval-first-passkey' },
    { event: 'step_complete', step: 'approval-first-passkey', status: 'skipped', reason },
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
    const row = (await screen.findByText('Approval passkey', { selector: 'li span' })).closest('li') as HTMLElement
    await waitFor(() => expect(row.querySelector('.sr-only')?.textContent).toBe('Skipped'))
    expect(screen.getByRole('navigation', { name: 'Installation steps' }).contains(row)).toBe(true)
  })

  async function openRail(reason?: string) {
    stubBackend(reason)
    render(<App />)
    fireEvent.change(await screen.findByPlaceholderText('Enter the passphrase to resume'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: /Resume from/ }))
    const row = (await screen.findByText('Approval passkey', { selector: 'li span' })).closest('li') as HTMLElement
    await waitFor(() => expect(row.querySelector('.sr-only')?.textContent).toBe('Skipped'))
    return row
  }

  it('shows the skipped line, and its detail once opened, for the reason approval-page-missing', async () => {
    const row = await openRail()
    expect(row.textContent).toContain(texts.skipped)
    fireEvent.click(row.querySelector('summary') as HTMLElement)
    expect(row.textContent).toContain(texts.skippedDetail)
  })

  it('shows no skipped line for another reason', async () => {
    const row = await openRail('something-else')
    expect(row.textContent).not.toContain(texts.skipped)
    expect(row.querySelector('summary')).toBeNull()
  })
})
