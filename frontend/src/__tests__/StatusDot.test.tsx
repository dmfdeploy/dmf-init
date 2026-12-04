import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { StatusDot, StatusDotMinimal } from '../shared/StatusDot'

afterEach(cleanup)

describe('StatusDot', () => {
  it('draws the skipped state with its own class and the word Skipped', () => {
    const { container } = render(<StatusDot status="skipped" />)
    const dot = container.querySelector('span[aria-hidden="true"].rounded-full') as HTMLElement
    expect(dot.className).toContain('bg-muted')
    expect(screen.getByText('Skipped', { selector: '.sr-only' })).toBeTruthy()
  })

  it('draws the skipped state apart from the done state', () => {
    const skipped = render(<StatusDotMinimal status="skipped" />).container.firstElementChild
    const done = render(<StatusDotMinimal status="ok" />).container.firstElementChild
    expect(skipped?.className).not.toBe(done?.className)
    expect(skipped?.getAttribute('title')).toBe('Skipped')
  })
})
