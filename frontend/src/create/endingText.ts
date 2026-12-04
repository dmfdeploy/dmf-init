import type { TextKey } from '../texts'

/**
 * The reason words of the approval step that show an approved line, with the
 * key of the line and whether its detail shows too. A word shows its line and
 * detail only when they hold on every path that ends the step with that word.
 */
const ENDINGS: Record<string, { key: TextKey; detail: boolean }> = {
  'refused-before-confirm': { key: 'refusedBeforeConfirm', detail: true },
  'no-answer-before-confirm': { key: 'noAnswerBeforeConfirm', detail: true },
  'check-stopped': { key: 'checkStopped', detail: true },
  'confirm-refused-first': { key: 'confirmRefusedFirst', detail: true },
  'confirm-refused-repeat': { key: 'confirmRefusedRepeat', detail: true },
  'ended-after-unknown': { key: 'endedAfterUnknown', detail: true },
  'change-pending': { key: 'changePending', detail: true },
  cancelled: { key: 'cancelled', detail: true },
  'session-ended': { key: 'sessionEnded', detail: true },
  'record-ended': { key: 'recordEnded', detail: true },
}

/** The key of the line for `word` and whether its detail shows, or undefined for a word with no approved line. */
export function ending(word: string): { key: TextKey; detail: boolean } | undefined {
  return Object.prototype.hasOwnProperty.call(ENDINGS, word) ? ENDINGS[word] : undefined
}
