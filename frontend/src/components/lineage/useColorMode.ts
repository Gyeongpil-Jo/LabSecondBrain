import { resolveTheme, useUi, type ResolvedTheme } from '@/lib/store'

/** The app theme as React Flow's `colorMode` (06 8.3). */
export function useColorMode(): ResolvedTheme {
  return resolveTheme(useUi((state) => state.theme))
}
