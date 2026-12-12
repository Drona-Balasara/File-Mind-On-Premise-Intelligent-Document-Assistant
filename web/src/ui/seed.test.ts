import { describe, expect, it } from 'vitest'
import { seedOf } from './seed'

describe('seedOf', () => {
  it('gives the same positive 31-bit seed for the same name', () => {
    expect(seedOf('ask-button')).toBe(seedOf('ask-button'))
    for (const name of ['', 'a', 'ask-button', 'documents-island', 'x'.repeat(500)]) {
      const s = seedOf(name)
      expect(Number.isInteger(s)).toBe(true)
      expect(s).toBeGreaterThan(0)
      expect(s).toBeLessThan(2 ** 31)
    }
  })

  it('gives different elements different strokes', () => {
    expect(seedOf('ask-button')).not.toBe(seedOf('upload-button'))
  })
})
