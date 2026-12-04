import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render } from '@testing-library/react'
import { FinishStep } from '../create/FinishStep'
import type { PackageBundle } from '../shared/usePackageBundle'
import { say, texts } from '../texts'

afterEach(cleanup)

const bundle = { downloaded: false, current: false, busy: false, error: null, downloadedAt: null, download: vi.fn() } as unknown as PackageBundle

function draw(approvalEnrolled?: boolean) {
  return render(
    <FinishStep
      checkpoints={[]}
      terminal={{ kind: 'complete', runId: 'r1', checkpoints: [1, 2, 3] }}
      onRevalidate={() => {}}
      bundle={bundle}
      approvalEnrolled={approvalEnrolled}
    />,
  )
}

describe('FinishStep approval warning', () => {
  it('shows the warning line, the word and the symbol when the step enrolled', () => {
    const { container } = draw(true)
    expect(container.textContent).toContain(say('warning').line)
    expect(container.textContent).toContain(texts.warningWord)
    const icon = Array.from(container.querySelectorAll('[aria-hidden="true"]')).find((el) => el.textContent?.includes('⚠'))
    expect(icon).toBeTruthy()
  })

  it('shows the detail only after the symbol is opened', () => {
    const { container } = draw(true)
    const details = container.querySelector('details') as HTMLDetailsElement
    expect(details.open).toBe(false)
    fireEvent.click(container.querySelector('summary') as HTMLElement)
    expect(details.open).toBe(true)
    expect(details.textContent).toContain(say('warning').detail)
  })

  it.each([undefined, false])('shows no warning when the flag is %s', (flag) => {
    const { container } = draw(flag)
    expect(container.textContent).not.toContain(texts.warningWord)
    expect(container.textContent).not.toContain(say('warning').line)
    expect(container.textContent).not.toContain('⚠')
  })

  it.each([true, false])('keeps every button enabled with the flag %s', (flag) => {
    const { container } = draw(flag)
    const buttons = Array.from(container.querySelectorAll('button'))
    expect(buttons.length).toBeGreaterThan(0)
    expect(buttons.every((b) => !b.disabled)).toBe(true)
  })
})
