import { useRef, useState } from 'react'
import { fill, texts } from '../texts'

/**
 * A short line with a symbol after it. The symbol opens the detail. With no
 * detail and no reference, the line shows alone. A reference ends the opened
 * detail on its own line. Each symbol keeps its own state and starts closed.
 */
export function InfoSymbol({ line, detail, reference }: { line: string; detail?: string; reference?: string }) {
  const [open, setOpen] = useState(false)
  const summary = useRef<HTMLElement>(null)

  if (detail === undefined && reference === undefined) return <p>{line}</p>

  return (
    <div>
      <p className="inline">{line}</p>
      <details
        className="inline"
        open={open}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && open) {
            setOpen(false)
            summary.current?.focus()
          }
        }}
      >
        <summary
          ref={summary}
          onClick={(e) => {
            e.preventDefault()
            setOpen((prev) => !prev)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              setOpen((prev) => !prev)
            }
          }}
          className="inline-flex h-6 w-11 cursor-pointer list-none items-center align-middle justify-center text-accent hover:text-accentSoft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent [&::-webkit-details-marker]:hidden"
        >
          <span className="sr-only">{texts.infoLabel}</span>
          <span
            aria-hidden="true"
            className="flex h-5 w-5 items-center justify-center rounded-full border-2 border-current font-serif text-xs font-bold leading-none before:content-['i']"
          />
        </summary>
        {detail !== undefined && <p className="block">{detail}</p>}
        {reference !== undefined && <p className="block">{fill(texts.referenceLine, { reference })}</p>}
      </details>
    </div>
  )
}
