import { describe, expect, it } from 'vitest'
import { SSEParser } from './sse'

describe('SSEParser', () => {
  it('parses events split across network chunks', () => {
    const p = new SSEParser()
    expect(p.push('event: delta\ndata: {"text":"Hel')).toEqual([])
    expect(p.push('lo"}\n\nevent: done\r\ndata: {}\r\n\r\n')).toEqual([
      { event: 'delta', data: '{"text":"Hello"}' },
      { event: 'done', data: '{}' },
    ])
  })

  it('skips keep-alive comments and joins multi-line data', () => {
    const p = new SSEParser()
    expect(p.push(': ping\n\ndata: a\ndata: b\n\n')).toEqual([{ event: 'message', data: 'a\nb' }])
  })
})
