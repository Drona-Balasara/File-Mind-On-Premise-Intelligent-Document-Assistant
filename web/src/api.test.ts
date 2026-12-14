import { describe, expect, it } from 'vitest'
import { pool } from './api'

const settle = () => new Promise((resolve) => setTimeout(resolve))

describe('pool', () => {
  it('runs at most size jobs at once and starts the rest in order as each one ends', async () => {
    const turn = pool(2)
    const started: number[] = []
    const finish: (() => void)[] = []
    const jobs = [0, 1, 2, 3].map((i) =>
      turn(() => {
        started.push(i)
        return new Promise<number>((resolve) => finish.push(() => resolve(i)))
      }),
    )
    expect(started).toEqual([0, 1])
    finish[0]()
    await settle()
    expect(started).toEqual([0, 1, 2])
    finish[1]()
    finish[2]()
    await settle()
    expect(started).toEqual([0, 1, 2, 3])
    finish[3]()
    expect(await Promise.all(jobs)).toEqual([0, 1, 2, 3])
  })

  it('frees the slot of a job that fails', async () => {
    const turn = pool(1)
    const failed = turn(() => Promise.reject(new Error('upload failed')))
    const next = turn(() => Promise.resolve('next ran'))
    await expect(failed).rejects.toThrow('upload failed')
    expect(await next).toBe('next ran')
  })
})
