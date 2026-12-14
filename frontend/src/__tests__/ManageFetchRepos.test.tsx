import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import ManageView from '../ManageView'

const json = (body: object, status = 200) => new Response(JSON.stringify(body), { status })
const LINE = 'Fetching replaces the checkouts that are here.'

async function restore(partial: boolean, fetchAnswer: Response) {
  const calls: { url: string; body: unknown }[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, body: typeof init?.body === 'string' ? JSON.parse(init.body) : null })
    if (url === '/api/manage/restore') {
      return json({
        session_id: 's1', env_id: 'e1', profile: 'p', schema_version: 1, checkpoint: 1, repos: [],
        age_key_path: 'a', answers_file_path: 'b', render_dir: 'c', verified: true,
        partial_checkouts: partial,
      })
    }
    return fetchAnswer
  }))
  const { container } = render(<ManageView />)
  const file = new File(['x'], 'b.tar.age')
  fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
  fireEvent.click(screen.getByText('Restore & verify'))
  await screen.findByText('Fetch repos')
  return calls
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('the Fetch repos button on Manage', () => {
  it('fetches and shows the result, and the line shows only for some checkouts', async () => {
    const calls = await restore(true, json({}))
    expect(screen.getByText(LINE)).toBeTruthy()
    fireEvent.click(screen.getByText('Fetch repos'))
    expect((await screen.findAllByText('Repos fetched.')).length).toBeGreaterThan(0)
    expect(calls.find((c) => c.url === '/api/repos/fetch')?.body).toEqual({})
    expect(screen.queryByText(LINE)).toBeNull()
  })

  it('shows the 409 text and no line when none or all checkouts are here', async () => {
    await restore(false, json({ detail: 'a run is in progress' }, 409))
    expect(screen.queryByText(LINE)).toBeNull()
    fireEvent.click(screen.getByText('Fetch repos'))
    await waitFor(() => expect(screen.getAllByText('a run is in progress').length).toBeGreaterThan(0))
  })
})
