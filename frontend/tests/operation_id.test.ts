import { describe, expect, it } from 'vitest'
import { operationId } from '@/utils/operation_id'
import { passwordProblem } from '@/utils/password'

describe('operationId', () => {
  it('builds a v4 UUID and never repeats', () => {
    const ids = new Set(Array.from({ length: 200 }, () => operationId()))
    expect(ids.size).toBe(200)
    for (const id of ids) {
      expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    }
  })
})

describe('passwordProblem', () => {
  it('accepts a strong password and explains refusals', () => {
    expect(passwordProblem('Correct-Horse-9')).toBeNull()
    expect(passwordProblem('short')).toBe('short')
    expect(passwordProblem('abcdefghijklmnop')).toBe('mix')
    expect(passwordProblem('Ab1-' + 'x'.repeat(80))).toBe('long')
  })
})
