// Split SSE frames off a buffer; frames can straddle network chunks, so keep the remainder.
export function readEvents(buffer, onEvent) {
  let frameEnd
  while ((frameEnd = buffer.indexOf('\n\n')) !== -1) {
    const frame = buffer.slice(0, frameEnd)
    buffer = buffer.slice(frameEnd + 2)
    const line = frame.split('\n').find((item) => item.startsWith('data: '))
    if (line) onEvent(JSON.parse(line.slice(6)))
  }
  return buffer
}
