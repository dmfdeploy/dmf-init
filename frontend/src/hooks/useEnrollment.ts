import { useEffect, useState } from 'react'
import { flagIfUnauthorized } from '../shared/sessionExpiry'

/** What `GET /api/bootstrap/enrollment/{run_id}` answers while the approval step holds a record. */
export type EnrollmentRecord = {
  stage: 'waiting' | 'compare'
  link: string
  code: string
  seconds_left: number
  notice: 'none' | 'not-finished' | 'no-answer' | 'no-answer-result'
  fingerprint?: string
}

const POLL_MS = 3000

/**
 * Reads the enrollment record at once, then every 3 seconds, while `active`.
 * Each answer is stored with the `compareSignal` its read started under, and the hook
 * returns an answer only while that signal is the current one. So the render that
 * receives a new `compareSignal` returns `null`, and the read for the new signal
 * follows at once. A 404 gives `null`; a failed call keeps the last answer for the current signal. The answer
 * lives only in this hook's state and is dropped when `active` turns false or the
 * component unmounts.
 */
export function useEnrollment(runId: string | null, active: boolean, compareSignal: number): EnrollmentRecord | null {
  const [stored, setStored] = useState<{ record: EnrollmentRecord | null; signal: number } | null>(null)

  useEffect(() => {
    if (!active || !runId) {
      setStored(null)
      return
    }
    let cancelled = false
    const read = async () => {
      try {
        const response = await fetch(`/api/bootstrap/enrollment/${runId}`, {
          credentials: 'same-origin',
          headers: { accept: 'application/json' },
        })
        if (flagIfUnauthorized(response) || cancelled) return
        const next = response.status === 200 ? ((await response.json()) as EnrollmentRecord) : undefined
        if (cancelled) return
        if (response.status === 404) setStored({ record: null, signal: compareSignal })
        else if (next) setStored({ record: next, signal: compareSignal })
      } catch {
        // No answer: keep the last screen.
      }
    }
    void read()
    const timer = setInterval(() => void read(), POLL_MS)
    return () => {
      cancelled = true
      clearInterval(timer)
    }
  }, [runId, active, compareSignal])

  return active && stored && stored.signal === compareSignal ? stored.record : null
}
