// Regular Jest tests. Nothing here imports TestLookup: the reporter in jest.config.js streams the results.

describe('login', () => {
  test('accepts a known user', () => {
    expect(1 + 1).toBe(2)
  })

  test('signs the user out', () => {
    expect('ok').toBe('ok')
  })
})

describe('checkout', () => {
  test('fails intentionally', () => {
    // Shows a FAILED result with its message and stack.
    const status = 500
    expect(status).toBe(200)
  })

  test.skip('pays with a voucher', () => {
    // Shows a SKIPPED result.
  })

  test.each([1, 2])('adds %i item(s) to the cart', (count) => {
    expect(count).toBeGreaterThan(0)
  })
})
