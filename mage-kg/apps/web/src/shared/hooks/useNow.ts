import { useEffect, useState } from 'react'

/** The time now, again at every `intervalMs`: for words that age (`derived 3 minutes ago`) and
 * would otherwise stay as they were drawn. */
export function useNow(intervalMs: number): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), intervalMs)
    return () => clearInterval(id)
  }, [intervalMs])
  return now
}
