import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { InfoSymbol } from '../shared/InfoSymbol'

afterEach(cleanup)

describe('InfoSymbol with an optional detail and a reference', () => {
  it('draws the line alone, with no summary, for no detail and no reference', () => {
    render(<InfoSymbol line="Only a line" />)
    expect(screen.getByText('Only a line')).toBeTruthy()
    expect(document.querySelector('summary')).toBeNull()
    expect(document.querySelector('details')).toBeNull()
  })

  it('draws the summary and the detail for a detail', () => {
    render(<InfoSymbol line="Short line" detail="The longer detail" />)
    expect(document.querySelector('summary')).not.toBeNull()
    expect(screen.getByText('The longer detail')).toBeTruthy()
  })

  it('ends the opened detail with the reference line', () => {
    render(<InfoSymbol line="Line" detail="Detail" reference="checkStopped" />)
    const details = document.querySelector('details') as HTMLDetailsElement
    fireEvent.click(details.querySelector('summary') as HTMLElement)
    const paragraphs = [...details.querySelectorAll('p')].map((p) => p.textContent)
    expect(details.open).toBe(true)
    expect(paragraphs).toEqual(['Detail', 'Reference: checkStopped'])
  })

  it('shows the symbol for a reference with no detail', () => {
    render(<InfoSymbol line="Line" reference="checkStopped" />)
    const details = document.querySelector('details') as HTMLDetailsElement
    expect([...details.querySelectorAll('p')].map((p) => p.textContent)).toEqual(['Reference: checkStopped'])
  })
})
