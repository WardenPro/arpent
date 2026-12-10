import { useCallback, useState, useSyncExternalStore } from 'react'

/**
 * « Installer l'application » : Chrome turns the site into an app on the home
 * screen (a WebAPK on Android) once the manifest is right. It announces that
 * it can with `beforeinstallprompt`; the event is kept here so a banner can
 * ask the person later, at a moment of our choosing. Safari has no such
 * event: on an iPhone the banner only says where Apple put the menu entry.
 */
export interface BeforeInstallPromptEvent extends Event {
  prompt(): Promise<void>
  readonly userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

/** What the banner can offer: Chrome's own dialog, the iPhone steps, or nothing. */
export type InstallOffer = 'prompt' | 'ios' | null

const KEY = 'arpent.install.dismissed'
/** « Plus tard » is a month, not forever: the phone may change, the mind too. */
export const SNOOZE_MS = 30 * 24 * 3600 * 1000

let deferred: BeforeInstallPromptEvent | null = null
let installed = false
const listeners = new Set<() => void>()

function emit() {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/**
 * Starts listening; called from main.tsx before the first render, because
 * Chrome fires the event once per page load, possibly before the app shows.
 */
export function listenForInstall(target: Window = window): void {
  target.addEventListener('beforeinstallprompt', (event) => {
    // Keeps Chrome's own mini-infobar away: the banner asks instead.
    event.preventDefault()
    deferred = event as BeforeInstallPromptEvent
    emit()
  })
  target.addEventListener('appinstalled', () => {
    deferred = null
    installed = true
    emit()
  })
}

/** Tests only: forget the captured event between cases. */
export function resetInstall(): void {
  deferred = null
  installed = false
  emit()
}

/** Already running as the installed app (Android standalone or iOS home screen). */
export function standalone(): boolean {
  const media = typeof window.matchMedia === 'function'
  return (
    (media && window.matchMedia('(display-mode: standalone)').matches) ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  )
}

export function isIos(ua: string = navigator.userAgent): boolean {
  return /iPhone|iPad|iPod/.test(ua)
}

/** A phone or a tablet: the « version téléphone » is not offered on a desktop. */
export function isMobile(ua: string = navigator.userAgent): boolean {
  return /Android|iPhone|iPad|iPod|Mobile/.test(ua)
}

export function snoozed(now: number = Date.now()): boolean {
  const at = Number(localStorage.getItem(KEY))
  return Number.isFinite(at) && at > 0 && now - at < SNOOZE_MS
}

function snooze() {
  localStorage.setItem(KEY, String(Date.now()))
}

export function useInstallOffer() {
  const event = useSyncExternalStore(subscribe, () => deferred)
  const done = useSyncExternalStore(subscribe, () => installed)
  const [hidden, setHidden] = useState(snoozed)

  let offer: InstallOffer = null
  if (!hidden && !done && isMobile() && !standalone()) {
    if (event) offer = 'prompt'
    else if (isIos()) offer = 'ios'
  }

  const dismiss = useCallback(() => {
    snooze()
    setHidden(true)
  }, [])

  const install = useCallback(async () => {
    if (!deferred) return
    const prompt = deferred
    // The event can only be used once, whatever the answer.
    deferred = null
    emit()
    await prompt.prompt()
    const { outcome } = await prompt.userChoice
    if (outcome === 'dismissed') dismiss()
  }, [dismiss])

  return { offer, install, dismiss }
}
