import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { Shell } from '../app/Shell'

afterEach(cleanup)

function renderRailWithSkippedStep() {
  return render(
    <Shell
      mode="create"
      onModeChange={() => {}}
      createPhase="connect"
      subItems={{ connect: [{ key: 'approval-first-passkey', label: 'Approval step', status: 'skipped' }] }}
    >
      <div />
    </Shell>,
  )
}

describe('Shell rail', () => {
  it('reads a skipped sub-item to a screen reader as Skipped, not Pending', () => {
    renderRailWithSkippedStep()
    const row = screen.getByText('Approval step').closest('li') as HTMLElement
    expect(row.querySelector('.sr-only')?.textContent).toBe('Skipped')
    expect(screen.queryByText('Pending', { selector: 'li .sr-only' })).toBeNull()
  })

  it('draws a skipped sub-item dot with the bg-muted class', () => {
    renderRailWithSkippedStep()
    const row = screen.getByText('Approval step').closest('li') as HTMLElement
    const dot = row.querySelector('span[aria-hidden="true"].rounded-full') as HTMLElement
    expect(dot.className).toContain('bg-muted')
  })

  it('draws the line of a sub-item and its detail behind the symbol', () => {
    render(
      <Shell
        mode="create"
        onModeChange={() => {}}
        createPhase="connect"
        subItems={{ connect: [{ key: 'a', label: 'Step A', status: 'skipped', line: 'A visible line', detail: 'Its detail' }] }}
      >
        <div />
      </Shell>,
    )
    const row = screen.getByText('Step A').closest('li') as HTMLElement
    expect(row.textContent).toContain('A visible line')
    fireEvent.click(row.querySelector('summary') as HTMLElement)
    expect(row.textContent).toContain('Its detail')
  })

  it('draws no line for a sub-item with no line', () => {
    renderRailWithSkippedStep()
    const row = screen.getByText('Approval step').closest('li') as HTMLElement
    expect(row.querySelector('summary')).toBeNull()
  })
})
