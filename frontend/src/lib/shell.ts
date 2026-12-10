import { createContext, useContext } from 'react'

/** What a page may ask of the app's frame: fold the rail, for the split view's room. */
export interface ShellControls {
  foldRail: () => void
}

export const ShellContext = createContext<ShellControls>({ foldRail: () => {} })

export function useShell(): ShellControls {
  return useContext(ShellContext)
}
