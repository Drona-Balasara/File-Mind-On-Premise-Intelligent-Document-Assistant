import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { Confirm } from './Confirm'

describe('Confirm', () => {
  it('names each box on a page by its own title', () => {
    const html = renderToStaticMarkup(
      <>
        {['Disable pc-1?', 'Token for pc-1'].map((title) => (
          <Confirm key={title} open={false} title={title} confirmLabel="OK" onConfirm={() => {}} onCancel={() => {}}>
            text
          </Confirm>
        ))}
      </>,
    )
    const ids = [...html.matchAll(/aria-labelledby="([^"]+)"/g)].map((m) => m[1])
    expect(new Set(ids).size).toBe(2)
    expect(ids.map((id) => html.match(new RegExp(`id="${id}">([^<]*)<`))?.[1])).toEqual([
      'Disable pc-1?',
      'Token for pc-1',
    ])
  })
})
