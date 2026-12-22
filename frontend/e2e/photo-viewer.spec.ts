import { expect, test } from './base'

/**
 * An ad's photo in full screen, with a mouse and a keyboard (the touch gestures
 * are in mobile.spec.ts): click and wheel zoom, arrows change the photo, and
 * Escape goes back to the gallery on the last photo seen.
 */
test('an ad’s photo opens in full screen, zooms, and closes on the last one seen', async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, 'mouse and keyboard only')
  await page.goto('/annonces/demo011')
  const enlarge = page.getByRole('button', { name: 'Agrandir la photo' })
  await enlarge.click()
  const viewer = page.getByRole('dialog', { name: 'Photos en plein écran' })
  await expect(viewer.getByText(/^1 \/ \d+$/)).toBeVisible()
  const photo = viewer.getByRole('img', { name: /^Photo \d+ sur \d+$/ })
  await expect
    .poll(() => photo.evaluate((img: HTMLImageElement) => img.naturalWidth))
    .toBeGreaterThan(0)
  const width = async () => Math.round((await photo.boundingBox())!.width)
  const whole = await width()

  // A click zooms in, a second one back out.
  await page.mouse.click(600, 400)
  await expect.poll(width).toBe(whole * 2.5)
  await page.mouse.click(600, 400)
  await expect.poll(width).toBe(whole)
  // So does the wheel; a drag then moves the photo and is not a click.
  await page.mouse.wheel(0, -300)
  await expect.poll(width).toBeGreaterThan(whole)
  const zoomed = await width()
  const left = (await photo.boundingBox())!.x
  await page.mouse.down()
  await page.mouse.move(560, 400, { steps: 5 })
  await page.mouse.up()
  await expect.poll(async () => (await photo.boundingBox())!.x).toBeLessThan(left)
  expect(await width()).toBe(zoomed)

  await page.keyboard.press('ArrowRight')
  await expect(viewer.getByText(/^2 \/ \d+$/)).toBeVisible()
  await expect.poll(width).toBe(whole)
  await page.keyboard.press('Escape')
  await expect(viewer).toHaveCount(0)
  await expect(enlarge).toBeFocused()
  await expect(page.getByRole('button', { name: /^Photo 2 sur/ })).toHaveAttribute(
    'aria-current',
    'true',
  )
})
