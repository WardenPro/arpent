import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import {
  isIos,
  isMobile,
  listenForInstall,
  resetInstall,
  snoozed,
  SNOOZE_MS,
  standalone,
} from '../lib/install'
import { InstallBanner } from './InstallBanner'

const ANDROID =
  'Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36'
const IPHONE =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1'
const DESKTOP =
  'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'

function userAgent(ua: string) {
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(ua)
}

/** Chrome's event, with the answer the person gives to its dialog. */
function offer(outcome: 'accepted' | 'dismissed' = 'accepted') {
  const event = Object.assign(new Event('beforeinstallprompt', { cancelable: true }), {
    prompt: vi.fn(() => Promise.resolve()),
    userChoice: Promise.resolve({ outcome }),
  })
  act(() => {
    window.dispatchEvent(event)
  })
  return event
}

const title = /Installer l’application sur votre téléphone/

beforeAll(() => listenForInstall())

afterEach(() => {
  vi.restoreAllMocks()
  act(() => resetInstall())
})

describe('InstallBanner', () => {
  it('stays hidden until Chrome says the site can be installed', () => {
    userAgent(ANDROID)
    render(<InstallBanner />)
    expect(screen.queryByText(title)).toBeNull()

    const event = offer()
    expect(event.defaultPrevented).toBe(true)
    expect(screen.getByText(title)).toBeVisible()
  })

  it('opens Chrome’s dialog on « Installer », then goes away', async () => {
    userAgent(ANDROID)
    render(<InstallBanner />)
    const event = offer('accepted')

    await userEvent.click(screen.getByRole('button', { name: 'Installer' }))
    expect(event.prompt).toHaveBeenCalledOnce()
    expect(screen.queryByText(title)).toBeNull()
    // Accepted: nothing to snooze, the app is on the home screen.
    expect(snoozed()).toBe(false)
  })

  it('remembers a refusal in Chrome’s dialog', async () => {
    userAgent(ANDROID)
    render(<InstallBanner />)
    offer('dismissed')
    await userEvent.click(screen.getByRole('button', { name: 'Installer' }))
    expect(snoozed()).toBe(true)
  })

  it('« Plus tard » hides it for a month', async () => {
    userAgent(ANDROID)
    const { unmount } = render(<InstallBanner />)
    offer()
    await userEvent.click(screen.getByRole('button', { name: 'Plus tard' }))
    expect(screen.queryByText(title)).toBeNull()
    unmount()

    // Next visit, Chrome offers again: still quiet.
    render(<InstallBanner />)
    offer()
    expect(screen.queryByText(title)).toBeNull()
    expect(snoozed(Date.now() + SNOOZE_MS + 1)).toBe(false)
  })

  it('goes away once the app is installed', () => {
    userAgent(ANDROID)
    render(<InstallBanner />)
    offer()
    act(() => {
      window.dispatchEvent(new Event('appinstalled'))
    })
    expect(screen.queryByText(title)).toBeNull()
  })

  it('is not offered on a desktop', () => {
    userAgent(DESKTOP)
    render(<InstallBanner />)
    offer()
    expect(screen.queryByText(title)).toBeNull()
  })

  it('is not offered inside the installed app', () => {
    userAgent(ANDROID)
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(display-mode: standalone)',
    }))
    render(<InstallBanner />)
    offer()
    expect(screen.queryByText(title)).toBeNull()
  })

  it('on an iPhone, says where Safari keeps the entry', async () => {
    userAgent(IPHONE)
    render(<InstallBanner />)
    expect(screen.getByText(title)).toBeVisible()
    expect(screen.getByText(/Sur l’écran d’accueil/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Installer' })).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByText(title)).toBeNull()
  })
})

describe('install helpers', () => {
  it('tells phones from desktops', () => {
    expect(isMobile(ANDROID)).toBe(true)
    expect(isMobile(IPHONE)).toBe(true)
    expect(isMobile(DESKTOP)).toBe(false)
    expect(isIos(IPHONE)).toBe(true)
    expect(isIos(ANDROID)).toBe(false)
  })

  it('reads the iOS home-screen flag', () => {
    vi.stubGlobal('matchMedia', undefined)
    Object.defineProperty(navigator, 'standalone', { value: true, configurable: true })
    expect(standalone()).toBe(true)
    Reflect.deleteProperty(navigator, 'standalone')
    expect(standalone()).toBe(false)
  })

  it('ignores a garbled snooze', () => {
    localStorage.setItem('arpent.install.dismissed', 'abc')
    expect(snoozed()).toBe(false)
  })
})
