// Server-Sent Events over fetch: EventSource cannot send the Authorization header or POST.

export type SSEvent = { event: string; data: string }

/** Feed text as it arrives; returns the complete events and keeps the unfinished tail. */
export class SSEParser {
  private buffer = ''

  push(text: string): SSEvent[] {
    this.buffer += text.replace(/\r\n?/g, '\n')
    const events: SSEvent[] = []
    let end: number
    while ((end = this.buffer.indexOf('\n\n')) !== -1) {
      const block = this.buffer.slice(0, end)
      this.buffer = this.buffer.slice(end + 2)
      let event = 'message'
      const data: string[] = []
      for (const line of block.split('\n')) {
        if (line.startsWith(':')) continue // keep-alive comment
        const colon = line.indexOf(':')
        const field = colon === -1 ? line : line.slice(0, colon)
        let value = colon === -1 ? '' : line.slice(colon + 1)
        if (value.startsWith(' ')) value = value.slice(1)
        if (field === 'event') event = value
        else if (field === 'data') data.push(value)
      }
      if (data.length) events.push({ event, data: data.join('\n') })
    }
    return events
  }
}
