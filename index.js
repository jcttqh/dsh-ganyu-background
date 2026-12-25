/** Host half of @local/animated-background. The Host authenticates both
 * same-origin /api routes. Only one visible client owns the shared voice.
 */
import net from 'node:net'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { existsSync } from 'node:fs'
import { spawn } from 'node:child_process'

export const inject = ['connection']

const pipeName = process.platform === 'darwin'
  ? join(homedir(), '.ganyu', 'voice.sock')
  : '\\\\.\\pipe\\GanyuVoice-Harness-v1'
const clientPattern = /^[A-Za-z0-9_.:-]{1,128}$/
const encoder = new TextEncoder()
const noStore = { 'cache-control': 'no-store' }
const idle = { type: 'dsh-ganyu-voice', mode: 'idle', mood: 'neutral',
  mouth: 0, form: 0, nod: 0, question: false }

function result(ok, status = 200) {
  return Response.json({ ok }, { status, headers: noStore })
}

async function bodyOf(request) {
  if (!/^application\/json(?:\s*;|$)/i.test(request.headers.get('content-type') || '')) return null
  try {
    const text = await request.text()
    if (text.length > 202000 || request.signal.aborted) return null
    const body = JSON.parse(text)
    return body && typeof body.client === 'string' && clientPattern.test(body.client) ? body : null
  } catch {
    return null
  }
}

export function apply(ctx) {
  const clients = new Map()
  let owner = null
  let socket = null
  let connected = false
  let stopped = false
  let timer = null
  let backoff = 150
  let launched = false
  function launchIfEnabled() {
    // The desktop tray owns opt-out. Never accept paths, commands or flags from a client.
    const cwd = process.env.GANYU_CHAT_HOME || 'E:/CodeX Project/Ganyu-Chat'
    if (process.platform !== 'win32' || launched || !owner || stopped || !existsSync(cwd+'/enabled.flag') || !existsSync(cwd+'/Ganyu.exe')) return
    launched = true
    try {
      const child = spawn(cwd+'/Ganyu.exe', [], { cwd, windowsHide:true, detached:true, stdio:'ignore' })
      child.on('error',()=>{})
      child.unref()
    } catch { /* User can still start the tray app directly. */ }
  }
  const keepalive = setInterval(() => {
    for (const client of clients.values()) client.ping()
  }, 20000)
  keepalive.unref()
  ctx.effect(() => () => {
    stopped = true
    clearInterval(keepalive)
    for (const target of clients.values()) target.close()
    disconnect()
  }, 'animated-background: local voice bridge')

  // Don't enqueue text while disconnected. Only current focus is restored.
  function send(data) {
    const s = socket
    if (!connected || !s || s.destroyed || !s.writable) return false
    try {
      const line = JSON.stringify(data) + '\n'
      if (Buffer.byteLength(line) > 202000) return false
      if (s.writableLength > 256 * 1024) {
        s.destroy()
        return false
      }
      s.write(line, 'utf8')
      return true
    } catch {
      s.destroy()
      return false
    }
  }

  function retry() {
    if (stopped || !clients.size || timer || socket) return
    timer = setTimeout(() => { timer = null; connect() }, backoff)
    timer.unref()
    backoff = Math.min(2000, backoff * 2)
  }

  function connect() {
    if (stopped || !clients.size || socket || timer || !['win32','darwin'].includes(process.platform)) return
    let s
    try { s = net.createConnection(pipeName) } catch { retry(); return }
    socket = s
    let tail = ''
    s.setEncoding('utf8')
    s.once('connect', () => {
      if (s !== socket) return
      connected = true
      backoff = 150
      send({ type: 'Focus', active: !!owner })
    })
    s.on('data', chunk => {
      if (s !== socket) return
      const lines = (tail + chunk).split('\n')
      tail = lines.pop()
      if (tail.length > 65536) { s.destroy(); return }
      if (!owner) return
      for (const line of lines) {
        if (!line || line.length > 65536) continue
        let pose
        try { pose = JSON.parse(line.trim()) } catch { continue }
        if (pose?.type === 'dsh-ganyu-voice') owner?.push(pose)
      }
    })
    s.on('error', error => {
      if (s===socket && error.code==='ENOENT') launchIfEnabled()
      s.destroy()
    })
    s.once('close', () => {
      if (s !== socket) return
      socket = null
      connected = false
      owner?.push(idle)
      retry()
    })
  }

  function disconnect() {
    clearTimeout(timer)
    timer = null
    backoff = 150
    const s = socket
    socket = null
    connected = false
    if (!s) return
    // Drain the final Focus=false before closing an established pipe.
    if (s.connecting || !s.writable) s.destroy()
    else s.end(() => s.destroy())
  }

  function focus(next) {
    // Repeated focus can mean a different chat inside the same window.
    // The companion starts a fresh focus epoch for every positive edge.
    if (owner === next) {
      if (next) send({ type: 'Focus', active: true })
      return
    }
    if (owner) {
      send({ type: 'Focus', active: false })
      owner.push(idle)
    }
    owner = next
    if (owner) send({ type: 'Focus', active: true })
  }

  async function voice(request) {
    const body = await bodyOf(request)
    if (!body) return result(false, 400)
    const target = clients.get(body.client)
    if (stopped || !target) return result(false)
    const { type, active, turn, text } = body
    if (type === 'Focus' && typeof active === 'boolean') {
      if (active) focus(target)
      else if (owner === target) focus(null)
      return result(true)
    }
    if (target !== owner) return result(false)
    if (!['UserPromptSubmit', 'Stop', 'Interrupt'].includes(type)
      || typeof turn !== 'string' || !turn.trim() || turn.length > 128 || /[\u0000-\u001f]/.test(turn))
      return result(false, 400)
    if (type === 'Stop') {
      if (typeof text !== 'string' || !text.trim() || text.length > 32768) return result(false, 400)
      return result(send({ type, turn, text }))
    }
    return result(send({ type, turn }))
  }

  async function frames(request) {
    const body = await bodyOf(request)
    if (!body || stopped || request.signal.aborted) return result(false, 400)
    const id = body.client
    const previous = clients.get(id)
    if (!previous && clients.size >= 16) return result(false, 429)
    let controller
    let latest = null
    let closed = false
    const target = { push, close, ping }
    function ping() {
      // Heartbeats never overwrite a queued pose or the opening ready line.
      if (!closed && latest === null && controller.desiredSize > 0) {
        push({ type: 'ping' })
      }
    }
    function push(pose) {
      if (closed) return
      // A suspended renderer needs only the newest pose when it resumes.
      latest = encoder.encode(JSON.stringify(pose) + '\n')
      flush()
    }
    function flush() {
      if (!closed && latest && controller.desiredSize > 0) {
        // A waiting reader may synchronously pull again during enqueue().
        const frame = latest
        latest = null
        controller.enqueue(frame)
      }
    }
    function close() {
      if (closed) return
      closed = true
      request.signal.removeEventListener('abort', close)
      if (clients.get(id) === target) clients.delete(id)
      if (owner === target) focus(null)
      if (!clients.size) disconnect()
      try { controller.close() } catch { /* The consumer already cancelled. */ }
    }
    const stream = new ReadableStream({
      start(c) {
        controller = c
        clients.set(id, target)
        previous?.close()
        request.signal.addEventListener('abort', close, { once: true })
        connect()
        push({ type: 'ready' })
      },
      pull: flush,
      cancel: close,
    })
    return new Response(stream, {
      headers: { ...noStore, 'content-type': 'application/x-ndjson; charset=utf-8' },
    })
  }

  for (const [name, fetch] of [['voice', voice], ['frames', frames]]) {
    // In DSH 0.3.0-rc.5 registerFetchRoute owns its disposer via owner.effect.
    ctx.connection.fetch.register({ path: '/api/localGanyu/' + name,
      methods: ['POST'], requestBody: 'buffered', fetch })
  }
}
