import assert from 'node:assert/strict'
import test from 'node:test'
import { readEvents } from './sse.js'

test('parses whole frames and joins split chunks', () => {
  const events = []
  let buffer = readEvents('data: {"type":"delta","text":"Hel', (event) => events.push(event))
  assert.deepEqual(events, [])
  buffer = readEvents(`${buffer}lo"}\n\n`, (event) => events.push(event))
  assert.equal(buffer, '')
  assert.deepEqual(events, [{ type: 'delta', text: 'Hello' }])
})

test('keeps a trailing partial frame buffered', () => {
  const events = []
  const buffer = readEvents('data: {"type":"delta","text":"a"}\n\ndata: {"type":"comp', (event) =>
    events.push(event),
  )
  assert.deepEqual(events, [{ type: 'delta', text: 'a' }])
  assert.equal(buffer, 'data: {"type":"comp')
})

test('ignores frames without a data line', () => {
  const events = []
  readEvents(': keep-alive\n\n', (event) => events.push(event))
  assert.deepEqual(events, [])
})
