import { expect, test } from '@playwright/test'

test('instructions open on first visit, persist dismissal, and reopen near the input', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('./')
  const instructions = page.getByRole('dialog', { name: 'How Explorer works' })
  const help = page.locator('#open-help')
  await expect(instructions).toBeVisible()
  await expect(instructions).toContainText('Preview up to 4 comments without a key.')
  await expect(instructions.getByRole('link', { name: 'Regulations.gov', exact: true })).toHaveAttribute(
    'href',
    'https://www.regulations.gov/search',
  )
  await expect(instructions.getByRole('link', { name: 'free Regulations.gov API key' })).toHaveAttribute(
    'href',
    'https://open.gsa.gov/api/regulationsgov/#getting-started',
  )
  await page.keyboard.press('Escape')
  await expect(instructions).toBeHidden()
  await expect(help).toBeFocused()
  await page.reload()
  await expect(instructions).toBeHidden()
  await help.click()
  await expect(instructions).toBeVisible()
  await instructions.getByRole('button', { name: 'Got it' }).click()
  await expect(help).toBeFocused()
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

test('first-visit instructions preserve a shared link destination', async ({ page }) => {
  await page.goto('./?data=example&view=comments')
  const instructions = page.getByRole('dialog', { name: 'How Explorer works' })
  await expect(instructions).toBeVisible()
  await instructions.getByRole('button', { name: 'Got it' }).click()
  await expect(page.getByRole('heading', { name: 'Original comments' })).toBeVisible()
  await expect(page).toHaveURL(/data=example&view=comments/)
})

test('a remembered demo key no longer shows as a connected personal key', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('public-comment-explorer.api-key.v1', 'DEMO_KEY')
  })
  await page.goto('./')
  await page.getByRole('button', { name: 'Got it' }).click()
  await expect(page.getByRole('button', { name: 'API key', exact: true })).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('public-comment-explorer.api-key.v1'))).toBeNull()
})
