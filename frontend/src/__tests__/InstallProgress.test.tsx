import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { InstallProgress } from '../create/InstallProgress'

afterEach(cleanup)

describe('InstallProgress', () => {
  it('counts a skipped step as complete', () => {
    window.matchMedia = (query: string) =>
      ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList
    render(
      <InstallProgress
        steps={['one', 'two', 'three', 'four']}
        stepStatuses={{ one: 'ok', two: 'skipped', three: 'running', four: 'pending' }}
        currentStep="three"
        checkpoints={[]}
        logs={[]}
        cursor={0}
        reconnectNote={null}
        streamError={null}
        terminal={null}
      />,
    )
    expect(screen.getByText('step 2 of 4')).toBeTruthy()
  })
})
