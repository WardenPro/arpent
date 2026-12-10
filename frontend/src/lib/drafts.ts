/**
 * What the person was typing to the agent, kept per conversation for as long
 * as the tab lives: leaving the page and coming back finds it again. In the
 * session's storage, not the browser's: a draft may hold their income, and it
 * should not outlive the tab on a shared computer.
 */
const PREFIX = 'arpent.draft.'

function storage(): Storage | null {
  try {
    return globalThis.sessionStorage ?? null
  } catch {
    return null // storage blocked by the browser: drafts simply are not kept
  }
}

export function readDraft(key: string): string {
  try {
    return storage()?.getItem(PREFIX + key) ?? ''
  } catch {
    return ''
  }
}

export function writeDraft(key: string, text: string): void {
  try {
    if (text) storage()?.setItem(PREFIX + key, text)
    else storage()?.removeItem(PREFIX + key)
  } catch {
    // Full or blocked: the draft stays on screen, only not kept.
  }
}
