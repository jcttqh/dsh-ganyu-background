'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

// Synthetic DSH observables only. Touching a full history window fails the test.
function source(initial) {
  const listeners = new Set()
  let snapshot = initial
  return {
    getSnapshot: () => snapshot,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
    publish(next) { snapshot = next; for (const fn of [...listeners]) fn() },
    size: () => listeners.size,
  }
}
function session(sessionId) {
  const eventSource = source({ revision: 1, get entries() { throw Error('history') } })
  const change = change => eventSource.publish({
    revision: eventSource.getSnapshot().revision + 1,
    get entries() { throw Error('history') }, change,
  })
  const append = (...entries) => change({ kind: 'append', entries })
  return { sessionId, eventSource, change, append }
}
function row(type, turn, data = {}) {
  return { type: 'event', event: { type, data: { turn, ...data } } }
}
const start = t => row('turn/start', t)
const end = (t, kind = 'completed') => row('turn/end', t, { reason: { kind } })
const text = text => ({ type: 'text', text })
const reply = (t, content, step = 0, interrupted = false) =>
  row('assistant/message', t, { step, message: { content }, interrupted })
const forbidden = { type: 'reasoning', get text() { throw Error('reasoning') } }
const hidden = { type: 'text', get text() { throw Error('not eligible') } }
const a = session('a'), b = session('b')
const main = source({ key: 'a' })
const ctx = { uiSession: { adapter: { current: main } }, sessions: { binding: id => ({ a, b })[id] } }
const window = new EventTarget()
let focused = true
const document = Object.assign(new EventTarget(), { visibilityState: 'visible', hasFocus: () => focused })
const focus = on => { focused = on; window.dispatchEvent(new Event(on ? 'focus' : 'blur')) }
const visible = on => {
  document.visibilityState = on ? 'visible' : 'hidden'
  document.dispatchEvent(new Event('visibilitychange'))
}
const watch = vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../events.js'), 'utf8') + '\nwatchGanyu',
  { window, document })
const received = []
const dispose = watch(ctx, e => received.push({ ...e }))
const expect = (...events) => assert.deepEqual(received.splice(0), events)
const active = { type: 'Focus', active: true }, inactive = { type: 'Focus', active: false }
const event = (type, turn, text) => text ? { type, turn, text } : { type, turn }
expect(active)
assert.equal(b.eventSource.size(), 0)
for (const kind of ['replace', 'prepend']) {
  a.change({ kind, get entries() { throw Error('history delta') } })
}
a.append({ type: 'transient', get event() { throw Error('transient') } })
expect()
a.append(start(1), start(1), reply(1, [text('working'), { type: 'tool-call' }]))
a.append(row('step/start', 1, { step: 1 }))
a.change({ kind: 'settle-assistant', entry: reply(1, [forbidden, text('你'), text('好')], 1) })
a.change({ kind: 'settle-assistant' })
a.append(end(1), end(1))
a.eventSource.publish(a.eventSource.getSnapshot())
expect(event('UserPromptSubmit', 'dsh:a:1'), event('Stop', 'dsh:a:1', '你好'))
a.append(reply(2, [text('not final')]), row('step/start', 2, { step: 1 }), end(2))
a.append(reply(3, [hidden, { type: 'tool-call' }]), end(3))
a.append(reply(4, [hidden], 0, true), end(4))
a.append(reply(5, [hidden]), end(5, 'aborted'))
for (let i = 2; i <= 5; ++i) assert.deepEqual(received.shift(), event('Interrupt', 'dsh:a:' + i))
focus(false)
a.append(start(6), reply(6, [hidden]), end(6))
a.append(start(7), reply(7, [text('back')]))
focus(true)
a.append(end(7))
expect(inactive, active, event('Stop', 'dsh:a:7', 'back'))
visible(false)
a.append(start(8), reply(8, [hidden]), end(8))
visible(true)
expect(inactive, active)
a.append(start(9), reply(9, [hidden]))
main.publish({ key: 'b' })
assert.equal(a.eventSource.size(), 0)
a.append(end(9))
b.append(start(1), reply(1, [text('x'.repeat(8191) + '🐱')]), end(1))
expect(event('UserPromptSubmit', 'dsh:a:9'), active,
  event('UserPromptSubmit', 'dsh:b:1'), event('Stop', 'dsh:b:1', 'x'.repeat(8191)))
main.publish({ key: undefined })
main.publish({ key: 'a' })
a.append(end(7))
expect(inactive, active)
dispose()
dispose()
assert.equal(main.size(), 0)
assert.equal(a.eventSource.size() + b.eventSource.size(), 0)
focus(false)
focus(true)
expect(inactive)
console.log('PASS current main binding, no history, text-only, no replay, visibility, session switch and dispose')
