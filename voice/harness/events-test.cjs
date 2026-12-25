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
const ctx = { uiSession: { adapter: { current: main } }, sessions: { binding: id => ({ ...({ a, b })[id] }) } }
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
// Changing foreground apps or minimizing must neither release the binding
// nor silence an already started or entirely background turn.
focus(false)
a.append(start(6), reply(6, [text('background')]), end(6))
a.append(start(7), reply(7, [text('back')]))
main.publish({ key: 'a' })
focus(true)
a.append(end(7))
expect(event('UserPromptSubmit', 'dsh:a:6'), event('Stop', 'dsh:a:6', 'background'),
  event('UserPromptSubmit', 'dsh:a:7'), event('Stop', 'dsh:a:7', 'back'))
visible(false)
focus(false)
a.append(start(8), reply(8, [forbidden, text('minimized')]), end(8))
expect(event('UserPromptSubmit', 'dsh:a:8'), event('Stop', 'dsh:a:8', 'minimized'))
visible(true)
focus(true)
a.append(end(8))
expect()
assert.equal(a.eventSource.size(), 1)
const child = reply(9, [hidden])
child.event.sessionId = 'child'
const other = row('assistant/message', 9, { sessionId: 'subtask', message: { content: [hidden] } })
a.append(child, other, { ...end(9), sessionId: 'child' }, row('subtask/end', 9))
expect()
visible(false)
a.append(start(9), reply(9, [hidden]))
main.publish({ key: 'b' })
assert.equal(a.eventSource.size(), 0)
a.append(end(9))
b.append(start(1), reply(1, [text('x'.repeat(8191) + '🐱')]), end(1))
expect(event('UserPromptSubmit', 'dsh:a:9'), active,
  event('UserPromptSubmit', 'dsh:b:1'), event('Stop', 'dsh:b:1', 'x'.repeat(8191)))
main.publish({ key: undefined })
assert.equal(b.eventSource.size(), 0)
b.append(start(2), reply(2, [hidden]), end(2))
main.publish({ key: undefined })
main.publish({ key: 'a' })
main.publish({ key: 'a' })
a.append(end(7))
expect(inactive, active)
visible(true)
focus(true)
expect()
dispose()
dispose()
assert.equal(main.size(), 0)
assert.equal(a.eventSource.size() + b.eventSource.size(), 0)
focus(false)
focus(true)
expect(inactive)

// No network. Drive the real NDJSON consumer with a synthetic renderer stream.
async function checkFrames() {
  let wire
  const body = new ReadableStream({ start(controller) { wire = controller } })
  const poses = []
  const frames = [{ isConnected: true, contentWindow: { postMessage: pose => poses.push(pose.mode) } }]
  const connect = vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../stream.js'), 'utf8') +
    '\nconnectGanyu', {
    window, document, watchGanyu: watch, TextDecoder, AbortController, performance,
    crypto: require('node:crypto').webcrypto, setInterval, clearInterval, setTimeout, clearTimeout,
    fetch: async route => route.endsWith('/frames')
      ? { ok: true, body, headers: { get: () => 'application/x-ndjson' } }
      : { ok: true, json: async () => ({ ok: true }) },
  })
  const release = connect(ctx, frames)
  const push = async (...rows) => {
    wire.enqueue(Buffer.from(rows.map(r => JSON.stringify(r) + '\n').join('')))
    await new Promise(resolve => setImmediate(resolve))
  }
  const pose = mode => ({type:'dsh-ganyu-voice', mode})
  try {
    await push({ type: 'ready' })
    poses.length = 0
    focus(false)
    await push(pose('speaking'))
    visible(false)
    await push(pose('thinking'), pose('done'))
    visible(true)
    await push(pose('speaking'))
    focus(true)
    assert.deepEqual(poses, ['speaking', 'done', 'speaking'])
  } finally {
    release()
    wire.close()
  }
}
checkFrames().then(() => console.log('PASS main binding, background finals, restored frames, no history, no replay, child/tool filtering, switch and dispose'))
  .catch(error => { console.error(error); process.exitCode = 1 })
