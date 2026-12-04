import type { TextKey } from '../texts'

/** The reason word of an ending of the approval step, and the key of its text. */
const ENDING_KEYS: Record<string, TextKey> = {
  'cancelled': 'cancelled',
  'refused-before-confirm': 'refusedBeforeConfirm',
  'no-answer-before-confirm': 'noAnswerBeforeConfirm',
  'session-ended': 'sessionEnded',
  'record-ended': 'recordEnded',
  'check-stopped': 'checkStopped',
  'confirm-refused-first': 'confirmRefusedFirst',
  'confirm-refused-repeat': 'confirmRefusedRepeat',
  'ended-after-unknown': 'endedAfterUnknown',
}

/** The key of the text for `word`, or undefined for a word with no approved text. */
export function endingKey(word: string): TextKey | undefined {
  return Object.prototype.hasOwnProperty.call(ENDING_KEYS, word) ? ENDING_KEYS[word] : undefined
}
