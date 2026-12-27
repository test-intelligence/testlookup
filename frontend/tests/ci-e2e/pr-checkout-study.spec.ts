/** Controlled, synthetic faults. A broken browser action always fails the study. */
import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

const checkout = readFileSync('tests/fixtures/pr-drafts/checkout.html', 'utf8')
const examples = [
  { name: 'original', from: '', to: '', existing: false, boundary: false, stock: false },
  { name: 'wrong unit price', from: 'price = 2500', to: 'price = 2600', existing: true, boundary: true, stock: false },
  { name: 'shipping threshold', from: 'subtotal >= 5000', to: 'subtotal > 5000', existing: false, boundary: true, stock: false },
  { name: 'stock limit', from: 'count >= stock', to: 'count > stock', existing: false, boundary: false, stock: true },
]

async function observe(page: Page, source: string) {
  const requests: string[] = []
  const errors: string[] = []
  page.on('request', request => requests.push(request.url()))
  page.on('pageerror', error => errors.push(error.name))
  await page.context().setOffline(true)
  await page.route('**/*', route => route.abort())
  await page.setContent(source)
  const add = page.getByRole('button', { name: 'Add' })
  const remove = page.getByRole('button', { name: 'Remove' })
  const total = page.getByLabel('Total')
  const quantity = page.getByLabel('Quantity')
  const shipping = page.getByLabel('Shipping')
  await expect(quantity).toHaveText('1')
  await expect(remove).toBeDisabled()
  const initial = await total.innerText()
  await add.click()
  await expect(quantity).toHaveText('2')
  const pair = [await shipping.innerText(), await total.innerText()]
  await add.click()
  await expect(quantity).toHaveText('3')
  const atLimit = await add.isDisabled()
  await remove.click()
  await expect(quantity).toHaveText('2')
  await expect(add).toBeEnabled()
  await remove.click()
  await expect(quantity).toHaveText('1')
  await expect(total).toHaveText(initial)
  await expect(shipping).toHaveText('$5.00')
  expect(errors).toEqual([])
  expect(requests).toEqual([])
  return { initial, pair, atLimit }
}

for (const sample of examples) {
  test(`Checkout study · ${sample.name}`, async ({ page }) => {
    let source = checkout
    if (sample.from) {
      expect(source.split(sample.from)).toHaveLength(2)
      source = source.replace(sample.from, sample.to)
    }
    const { initial, pair, atLimit } = await observe(page, source)
    expect({
      existing: initial !== '$30.00',
      boundary: pair[0] !== '$0.00' || pair[1] !== '$50.00',
      stock: !atLimit,
    }).toEqual({ existing: sample.existing, boundary: sample.boundary, stock: sample.stock })
  })
}
