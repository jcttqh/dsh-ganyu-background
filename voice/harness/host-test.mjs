// Node 24, transport-only tests. No connection to the app or a real pipe.
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { readFile } from 'node:fs/promises'
import net from 'node:net'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

const source = await readFile(new URL('../../index.js', import.meta.url), 'utf8')
const { apply, inject } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'))
const pipes = []
const routes = new Map()
const cleanups = []
class Pipe extends EventEmitter {
  writable = true
  destroyed = false
  connecting = true
  written = []
  writableLength = 0
  setEncoding(name) { assert.equal(name, 'utf8') }
  open() { this.connecting = false; this.emit('connect') }
  write(line) {
    assert.ok(line.endsWith('\n'))
    assert.equal(line.split('\n').length, 2)
    this.written.push(JSON.parse(line))
    return true
  }
  destroy() {
    if (this.destroyed) return
    this.destroyed = true
    this.writable = false
    this.emit('close')
  }
  end(done) { done() }
}
const original = net.createConnection
const realInterval = globalThis.setInterval
let heartbeat
net.createConnection = name => {
  assert.equal(name, process.platform === 'darwin' ? join(homedir(), '.ganyu', 'voice.sock') : String.raw`\\.\pipe\GanyuVoice-Harness-v1`)
  const p = new Pipe()
  pipes.push(p)
  return p
}
const ctx = {
  connection: { fetch: { register(entry) {
    assert.deepEqual(entry.methods, ['POST'])
    assert.equal(entry.requestBody, 'buffered')
    routes.set(entry.path, entry.fetch)
  } } },
  effect(fn) { cleanups.push(fn()) },
}
const request = (path, data, signal) => {
  const url = '/api/localGanyu/' + path
  return routes.get(url)(new Request('https://mock.invalid' + url, {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(data), signal,
  }))
}
async function voice(client, data) {
  return (await (await request('voice', { client, ...data })).json()).ok
}
async function read(reader) {
  const { value, done } = await reader.read()
  assert.ok(!done)
  return JSON.parse(new TextDecoder().decode(value))
}
async function frames(client, signal) {
  const r = await request('frames', { client }, signal)
  const reader = r.body.getReader()
  assert.deepEqual(await read(reader), { type: 'ready' })
  return reader
}
const focused = { type: 'Focus', active: true }
const blurred = { type: 'Focus', active: false }
const speech = { type: 'Stop', turn: 'turn.1', text: '第一行\n第二行。' }
const pose = { type: 'dsh-ganyu-voice', mode: 'speaking', mouth: .7, meter: { level: 2 } }
try {
  assert.deepEqual(inject, ['connection'])
  globalThis.setInterval = (fn, ms) => {
    assert.equal(ms, 20000)
    heartbeat = fn
    return realInterval(fn, ms)
  }
  apply(ctx)
  globalThis.setInterval = realInterval
  assert.equal(routes.size, 2)
  assert.equal(pipes.length, 0)
  assert.equal(await voice('a', focused), false)
  const a = await frames('a')
  heartbeat()
  assert.deepEqual(await read(a), { type: 'ping' })
  assert.ok(await voice('a', focused))
  assert.equal(await voice('a', speech), false)
  const s = pipes[0]
  s.open()
  assert.deepEqual(s.written, [focused])
  assert.ok(await voice('a', focused))
  assert.deepEqual(s.written, [focused, focused])
  assert.ok(await voice('a', { ...speech, extra: 'ignored' }))
  assert.deepEqual(s.written.at(-1), speech)
  assert.equal(await voice('a', { ...speech, text: '' }), false)
  assert.equal(await voice('a', { ...speech, type: 'other' }), false)
  s.emit('data', '\uFEFF{"type":"ignore"}\nBAD\n' + JSON.stringify(pose).slice(0, 5))
  s.emit('data', JSON.stringify(pose).slice(5) + '\r\n')
  assert.deepEqual(await read(a), pose)
  const controller = new AbortController()
  const b = await frames('b', controller.signal)
  assert.equal(pipes.length, 1)
  assert.equal(await voice('b', speech), false)
  assert.ok(await voice('b', focused))
  assert.deepEqual(s.written.slice(-2), [blurred, focused])
  assert.equal((await read(a)).mode, 'idle')
  assert.equal(await voice('a', speech), false)
  assert.ok(await voice('a', blurred))
  assert.deepEqual(s.written.at(-1), focused)
  s.emit('data', JSON.stringify(pose) + '\n')
  assert.deepEqual(await read(b), pose)
  controller.abort()
  assert.deepEqual(s.written.at(-1), blurred)
  assert.equal((await b.read()).done, true)
  assert.ok(await voice('a', focused))
  s.emit('error', new Error('offline'))
  assert.equal((await read(a)).mode, 'idle')
  assert.equal(await voice('a', speech), false)
  await delay(240)
  assert.equal(pipes.length, 2)
  const t = pipes[1]
  t.open()
  assert.deepEqual(t.written, [focused])
  for (let i = 0; i < 100; i++) t.emit('data', JSON.stringify({ ...pose, i }) + '\n')
  heartbeat()
  assert.equal((await read(a)).i, 0)
  assert.equal((await read(a)).i, 99)
  const replacement = await frames('a')
  assert.deepEqual(t.written.at(-1), blurred)
  assert.ok(await voice('a', focused))
  assert.equal((await a.read()).done, true)
  assert.ok(await voice('a', { type: 'Interrupt', turn: 'turn.1' }))
  await replacement.cancel()
  assert.deepEqual(t.written.at(-1), blurred)
  assert.ok(t.destroyed)
  const c = await frames('c')
  pipes[2].open()
  await voice('c', focused)
  while (cleanups.length) cleanups.pop()()
  assert.equal((await c.read()).done, true)
  assert.deepEqual(pipes[2].written.at(-1), blurred)
  assert.ok(pipes[2].destroyed)
  console.log('PASS host: pipe, packet validation, owner, frames, cancellation, reconnect, coalescing, unload')
} finally {
  while (cleanups.length) cleanups.pop()()
  net.createConnection = original
  globalThis.setInterval = realInterval
}
