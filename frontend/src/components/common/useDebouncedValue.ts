import { useEffect, useState } from 'react'

/** `value` after it has stayed the same for `delayMs` (06 2.7: 150 ms for name suggestions). */
export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs)
    return () => clearTimeout(timer)
  }, [value, delayMs])
  return debounced
}
