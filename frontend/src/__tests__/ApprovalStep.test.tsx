import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { createElement } from 'react'
import { ApprovalStep } from '../create/ApprovalStep'
import type { EnrollmentRecord } from '../hooks/useEnrollment'
import { say, texts } from '../texts'

const qr = vi.hoisted(() => ({ values: [] as string[] }))
vi.mock('qrcode.react', () => ({
  QRCodeSVG: ({ value, size, level, ...rest }: { value: string; size: number; level: string }) => {
    void size
    void level
    qr.values.push(value)
    return createElement('svg', rest)
  },
}))

afterEach(() => {
  cleanup()
  qr.values.length = 0
})

const LINK = 'https://approval.example.test/#FAKESESSION.first'
const CODE = 'ABCD2345'
const FP = 'FAKE FAKE FAKE FAKE'
const waiting: EnrollmentRecord = { stage: 'waiting', link: LINK, code: CODE, seconds_left: 500, notice: 'none' }
const compare: EnrollmentRecord = { stage: 'compare', link: LINK, code: CODE, seconds_left: 400, notice: 'none', fingerprint: FP }

function draw(props: Partial<Parameters<typeof ApprovalStep>[0]> = {}) {
  const onServiceRetry = vi.fn()
  const onCompare = vi.fn()
  const view = render(
    <ApprovalStep record={null} pauseId={null} enrolled={false} busy={false} onServiceRetry={onServiceRetry} onCompare={onCompare} {...props} />,
  )
  return { ...view, onServiceRetry, onCompare }
}

const open = (container: HTMLElement) => fireEvent.click(container.querySelector('summary') as HTMLElement)
const buttons = (container: HTMLElement) => Array.from(container.querySelectorAll('button')).map((b) => b.textContent)

describe('ApprovalStep', () => {
  it('row 2: the service wait shows its line, no detail and no info symbol, and Check again', () => {
    const { container, onServiceRetry } = draw({ pauseId: 'approval-service-wait' })
    const { line, detail } = say('reportMissing', { button: texts.checkAgainButton })
    expect(screen.getByRole('heading').textContent).toBe(texts.stepTitle)
    expect(container.textContent).toContain(line)
    expect(detail).toBeDefined()
    expect(container.textContent).not.toContain(detail)
    expect(container.querySelector('summary')).toBeNull()
    expect(buttons(container)).toEqual([texts.checkAgainButton])
    fireEvent.click(screen.getByRole('button', { name: texts.checkAgainButton }))
    expect(onServiceRetry).toHaveBeenCalledTimes(1)
  })

  describe('after a compare action clears the pause', () => {
    const afterAction = (button: string) => {
      const view = draw({ record: compare, pauseId: 'approval-compare' })
      fireEvent.click(screen.getByRole('button', { name: button }))
      view.rerender(
        <ApprovalStep record={compare} pauseId={null} enrolled={false} busy={false} onServiceRetry={view.onServiceRetry} onCompare={view.onCompare} />,
      )
      return view.container
    }

    it('shows no line after a cancel', () => {
      expect(afterAction(texts.cancelButton).textContent).not.toContain(texts.confirming)
    })

    it('keeps showing the confirming line after a match', () => {
      expect(afterAction(texts.matchButton).textContent).toContain(texts.confirming)
    })

    it('keeps showing the confirming line after try again', () => {
      const view = draw({ record: { ...compare, notice: 'no-answer' }, pauseId: 'approval-compare' })
      fireEvent.click(screen.getByRole('button', { name: texts.tryAgainButton }))
      view.rerender(
        <ApprovalStep record={compare} pauseId={null} enrolled={false} busy={false} onServiceRetry={view.onServiceRetry} onCompare={view.onCompare} />,
      )
      expect(view.container.textContent).toContain(texts.confirming)
    })
  })

  it('row 3: with no record and no pause it says it is getting a code', () => {
    const { container } = draw()
    expect(container.textContent).toContain(texts.starting)
    expect(buttons(container)).toEqual([])
  })

  it('row 4: I1 shows the line, the QR, the address, the code and the wait line', () => {
    const { container } = draw({ record: waiting })
    for (const t of [texts.scanLine, texts.scanAddressLabel, texts.scanCodeLabel, texts.scanWait, LINK, CODE]) {
      expect(container.textContent).toContain(t)
    }
    expect(container.querySelector('svg')?.getAttribute('aria-label')).toBe(texts.scanQrLabel)
    expect(container.querySelector('svg')?.getAttribute('role')).toBe('img')
    expect(buttons(container)).toEqual([])
  })

  it('row 4: the QR value is the link and holds no code', () => {
    draw({ record: waiting })
    expect(qr.values).toEqual([LINK])
    expect(qr.values[0]).not.toContain(CODE)
  })

  it('row 4: the code is element text only, in no attribute', () => {
    const { container } = draw({ record: waiting })
    const holders = Array.from(container.querySelectorAll('*')).filter((el) => el.children.length === 0 && el.textContent === CODE)
    expect(holders.length).toBe(1)
    for (const el of Array.from(container.querySelectorAll('*'))) {
      for (const attr of Array.from(el.attributes)) expect(attr.value).not.toContain(CODE)
    }
  })

  it('row 5: I2 shows the line, the characters and both buttons, and no code', () => {
    const { container } = draw({ record: compare, pauseId: 'approval-compare' })
    for (const t of [texts.compareLine, texts.compareCharactersLabel, FP]) expect(container.textContent).toContain(t)
    expect(buttons(container)).toEqual([texts.matchButton, texts.cancelButton])
    expect(container.textContent).not.toContain(CODE)
    expect(container.textContent).not.toContain(LINK)
  })

  it('row 5: the buttons call onCompare with match and cancel', () => {
    const { onCompare } = draw({ record: compare, pauseId: 'approval-compare' })
    fireEvent.click(screen.getByRole('button', { name: texts.matchButton }))
    expect(onCompare).toHaveBeenLastCalledWith('match')
    fireEvent.click(screen.getByRole('button', { name: texts.cancelButton }))
    expect(onCompare).toHaveBeenLastCalledWith('cancel')
  })

  it('row 6: at compare with no pause it says Confirming and shows no button, no characters, no code', () => {
    const { container } = draw({ record: compare })
    expect(container.textContent).toContain(texts.confirming)
    expect(buttons(container)).toEqual([])
    expect(container.textContent).not.toContain(FP)
    expect(container.textContent).not.toContain(CODE)
  })

  it.each([
    [7, 'not-finished', 'confirmUnknown'],
    [8, 'no-answer', 'noAnswerAtConfirm'],
    [9, 'no-answer-result', 'noAnswerAtResult'],
  ] as const)('row %i: the notice %s shows its text and only Try again', (_row, notice, key) => {
    const { container, onCompare } = draw({ record: { ...compare, notice }, pauseId: 'approval-compare' })
    const { line, detail } = say(key)
    expect(container.textContent).toContain(line)
    open(container)
    expect(container.textContent).toContain(detail)
    expect(buttons(container)).toEqual([texts.tryAgainButton])
    expect(container.textContent).not.toContain(texts.matchButton)
    expect(container.textContent).not.toContain(texts.cancelButton)
    expect(container.textContent).not.toContain(CODE)
    fireEvent.click(screen.getByRole('button', { name: texts.tryAgainButton }))
    expect(onCompare).toHaveBeenCalledWith('again')
  })

  it('row 10: enrolled shows the I3 line and nothing else of the step', () => {
    const { container } = draw({ enrolled: true, record: waiting })
    expect(container.textContent).toBe(texts.enrolled)
  })

  it('disables every button while busy', () => {
    const { container } = draw({ record: compare, pauseId: 'approval-compare', busy: true })
    expect(Array.from(container.querySelectorAll('button')).every((b) => b.disabled)).toBe(true)
  })

  it.each([
    ['service wait', { pauseId: 'approval-service-wait' as const }],
    ['I2', { record: compare, pauseId: 'approval-compare' as const }],
  ])('shows no raw pause id on the %s screen', (_name, props) => {
    const { container } = draw(props)
    expect(container.textContent).not.toContain('approval-')
  })

  it('holds no attribute with the code or the characters at any stage', () => {
    for (const record of [waiting, compare]) {
      const { container } = draw({ record, pauseId: record === compare ? 'approval-compare' : null })
      for (const el of Array.from(container.querySelectorAll('*'))) {
        for (const attr of Array.from(el.attributes)) {
          expect(attr.value).not.toContain(CODE)
          expect(attr.value).not.toContain(FP)
        }
      }
      cleanup()
    }
  })
})
