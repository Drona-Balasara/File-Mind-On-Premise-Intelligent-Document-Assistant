import { expect, test } from '@playwright/test'

// One person's path through File Mind: sign in, upload a document, ask about it and get a
// cited answer, then summarize it. The models are a fake Ollama with fixed replies
// (scripts/e2e.py); everything else is the real server, worker and app.

const FILE = 'travel-policy.txt'
const POLICY = `Travel policy.
Staff may book hotels up to 140 euros a night in Berlin and 110 euros elsewhere.
Train travel is second class unless the trip is longer than four hours.
Expense claims must be filed within 30 days with the original receipts.
`

test('sign in, upload, ask with a citation, and summarize', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill(process.env.E2E_EMAIL ?? '')
  await page.getByLabel('Password').fill(process.env.E2E_PASSWORD ?? '')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app\/documents$/)

  await page.locator('input[type=file]').setInputFiles({
    name: FILE,
    mimeType: 'text/plain',
    buffer: Buffer.from(POLICY),
  })
  const row = page.getByRole('listitem').filter({ hasText: FILE })
  await expect(row.getByText('Ready')).toBeVisible({ timeout: 60_000 })

  // A full page load: the session comes back from the refresh cookie.
  await page.goto('/app/ask')
  await page.getByLabel('Question').fill('What is the hotel limit in Berlin?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByText('The answer is ready.')).toBeAttached({ timeout: 60_000 })
  await expect(page.getByText('Hotels in Berlin cost up to 140 euros a night')).toBeVisible()
  const citation = page.locator('sup.cite').getByRole('link', { name: '1', exact: true })
  await expect(citation).toBeVisible()
  await expect(page.locator('li.is-cited')).toContainText(FILE)

  await page.goto('/app/documents')
  await page.getByRole('button', { name: `Summary of ${FILE}` }).click()
  await page.getByRole('button', { name: 'Summarize', exact: true }).click()
  await expect(page.getByText('A travel policy for staff.')).toBeVisible({ timeout: 60_000 })
})
