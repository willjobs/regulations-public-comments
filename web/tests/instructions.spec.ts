import { expect, test } from '@playwright/test'

test('the guide stays closed until asked for, then returns focus to its opener', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./')
  const instructions = page.getByRole('dialog', { name: 'How Explorer works' })
  const newcomer = page.getByRole('button', { name: 'New to public comments?' })
  await expect(newcomer).toHaveId('open-help')
  await expect(instructions).toBeHidden()
  await newcomer.click()
  await expect(instructions).toContainText('preview up to 4 comments without a key.')
  await expect(instructions.getByRole('link', { name: 'Regulations.gov search' })).toHaveAttribute(
    'href',
    'https://www.regulations.gov/search',
  )
  await expect(instructions.getByRole('link', { name: 'free Regulations.gov API key' })).toHaveAttribute(
    'href',
    'https://open.gsa.gov/api/regulationsgov/#getting-started',
  )
  await page.keyboard.press('Escape')
  await expect(instructions).toBeHidden()
  await expect(newcomer).toBeFocused()
  await newcomer.click()
  await instructions.getByRole('button', { name: 'Got it' }).click()
  await expect(newcomer).toBeFocused()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  const menu = page.getByRole('button', { name: 'Menu', exact: true })
  await menu.click()
  await page
    .getByRole('navigation', { name: 'Main navigation' })
    .getByRole('button', { name: 'How it works' })
    .click()
  await expect(instructions).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(menu).toBeFocused()
})

test('a shared link opens its destination without a dialog', async ({ page }) => {
  await page.goto('./?data=example&view=comments')
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'How Explorer works' })).toBeHidden()
  await expect(page).toHaveURL(/data=example&view=comments/)
})

test('a remembered demo key no longer shows as a connected personal key', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('public-comment-explorer.api-key.v1', 'DEMO_KEY')
  })
  await page.goto('./')
  await expect(page.getByRole('button', { name: 'API key', exact: true })).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('public-comment-explorer.api-key.v1'))).toBeNull()
})

test('the menu closes on Escape, outside clicks and tabbing away', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 })
  await page.goto('./')
  const menu = page.getByRole('button', { name: 'Menu', exact: true })
  const about = page.getByRole('link', { name: 'About' })
  await menu.focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('Tab')
  await expect(
    page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name: 'Explore' }),
  ).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(about).toBeHidden()
  await expect(menu).toBeFocused()
  await menu.click()
  await page.mouse.click(10, 500)
  await expect(about).toBeHidden()
  // The tap that closes the menu does not also press what is under it.
  const help = page.getByRole('button', { name: 'New to public comments?' })
  const box = (await help.boundingBox())!
  await menu.click()
  await page.mouse.click(box.x + 5, box.y + box.height / 2)
  await expect(about).toBeHidden()
  await expect(page.getByRole('dialog')).toBeHidden()
  await menu.click()
  await page.getByRole('button', { name: 'API key' }).focus()
  await page.keyboard.press('Tab')
  await expect(about).toBeHidden()
  await page.setViewportSize({ width: 1024, height: 700 })
  await expect(about).toBeVisible()
  await expect(menu).toBeHidden()
})
