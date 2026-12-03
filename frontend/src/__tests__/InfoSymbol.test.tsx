import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { InfoSymbol } from '../shared/InfoSymbol'
import { texts } from '../texts'

afterEach(cleanup)

function drawSymbol() {
  render(<InfoSymbol line="Short line" detail="The longer detail" />)
  const details = document.querySelector('details') as HTMLDetailsElement
  const summary = details.querySelector('summary') as HTMLElement
  return { details, summary }
}

describe('InfoSymbol', () => {
  it('starts closed', () => {
    const { details } = drawSymbol()
    expect(details.open).toBe(false)
  })

  it('after one click on the summary, the details element is open', () => {
    const { details, summary } = drawSymbol()
    fireEvent.click(summary)
    expect(details.open).toBe(true)
  })

  it('after two clicks on the summary, the details element is closed', () => {
    const { details, summary } = drawSymbol()
    fireEvent.click(summary)
    fireEvent.click(summary)
    expect(details.open).toBe(false)
  })

  it('after Enter on the summary, the details element is open', () => {
    const { details, summary } = drawSymbol()
    fireEvent.keyDown(summary, { key: 'Enter' })
    expect(details.open).toBe(true)
  })

  it('after Space on the summary, the details element is open', () => {
    const { details, summary } = drawSymbol()
    fireEvent.keyDown(summary, { key: ' ' })
    expect(details.open).toBe(true)
  })

  it('after Escape on an open details element, it is closed and the summary has focus', () => {
    const { details, summary } = drawSymbol()
    fireEvent.click(summary)
    fireEvent.keyDown(details, { key: 'Escape' })
    expect(details.open).toBe(false)
    expect(document.activeElement).toBe(summary)
  })

  it('after Escape on a closed details element, it is still closed', () => {
    const { details } = drawSymbol()
    fireEvent.keyDown(details, { key: 'Escape' })
    expect(details.open).toBe(false)
  })

  it('after the key a on the summary, the details element is still closed', () => {
    const { details, summary } = drawSymbol()
    fireEvent.keyDown(summary, { key: 'a' })
    expect(details.open).toBe(false)
  })

  it('the details element is the next sibling of the line element', () => {
    const { details } = drawSymbol()
    expect(details.previousElementSibling).toBe(screen.getByText('Short line'))
  })

  it('the summary text is the label, it holds an aria-hidden element and it has no title', () => {
    const { summary } = drawSymbol()
    expect(summary.textContent).toBe(texts.infoLabel)
    expect(summary.querySelector('[aria-hidden="true"]')).not.toBeNull()
    expect(summary.hasAttribute('title')).toBe(false)
  })
})
