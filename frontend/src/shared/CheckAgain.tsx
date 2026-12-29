import { texts } from '../texts'

const streamTexts = {
  waiting: 'Waiting for operator pauses…',
  stopped: 'The installer stopped reading updates from the server.',
  reconnect: 'Reconnect',
  quiet: 'If this page stops updating, you can reconnect.',
}

/** A click restarts the stream read from where it stopped. */
export function CheckAgainButton({ onCheckAgain, label = texts.checkAgainButton }: { onCheckAgain: () => void; label?: string }) {
  return (
    <button
      type="button"
      onClick={onCheckAgain}
      className="rounded-md border border-border bg-white/5 px-2.5 py-1 text-xs font-semibold text-text transition hover:bg-white/10"
    >
      {label}
    </button>
  )
}

/** The waiting line with Check again beside it. Once the retries are used up, the stopped line replaces the waiting line. */
export function CheckAgain({ stopped, onCheckAgain }: { stopped: boolean; onCheckAgain: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-center gap-3">
      <p className="text-sm text-muted">{stopped ? streamTexts.stopped : streamTexts.waiting}</p>
      <CheckAgainButton onCheckAgain={onCheckAgain} />
    </div>
  )
}

/** For screens where silence is normal. It offers a reconnect and claims a failure only once the retries are used up. */
export function ReconnectOffer({ stopped, error, onCheckAgain }: { stopped: boolean; error?: string | null; onCheckAgain: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <p className="text-sm text-muted">{stopped ? (error ?? streamTexts.stopped) : streamTexts.quiet}</p>
      <CheckAgainButton onCheckAgain={onCheckAgain} label={streamTexts.reconnect} />
    </div>
  )
}
