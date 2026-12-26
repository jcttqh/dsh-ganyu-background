// The Codex hook returns an empty decision. No context updates or API calls.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const net = require('node:net')
const {spawn} = require('node:child_process')
const test = process.argv[2] === '--test'
function boundThread() {
  try {
    const p = (process.env.GANYU_CODEX_SESSION?.trim() || fs.readFileSync(
      path.join(__dirname,'codex-session.local.txt'),'utf8').trim())
    if (!/^[a-z]:[\\/]/i.test(p)) return
    return /^rollout-.*-([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\.jsonl$/i.exec(
      path.win32.basename(p))?.[1].toLowerCase()
  } catch {}
}
const follow = fs.existsSync(path.join(__dirname,'codex-follow.local.flag'))
const thread = follow ? 'desktop-v1' : boundThread() || (test ? 'unbound' : null)
const pipe = '\\\\.\\pipe\\GanyuChat-' + thread + (test ? '-test' : '')
const normal = p => path.resolve(p.replace(/^\\\\\?\\(?=[a-z]:\\)/i,'')).toLowerCase()
const project = normal(path.resolve(!test && process.env.GANYU_CODEX_PROJECT || path.resolve(__dirname,'..')))
function packet(e) {
  if (!thread || !e || typeof e.cwd !== 'string' ||
      normal(e.cwd) !== project || e.agent_id || e.parent_thread_id) return
  const session = e.session_id
  if (follow && !test) {
    if (typeof session !== 'string' || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(session)) return
  } else if (session !== thread) return
  const type = e.hook_event_name
  if (!['Stop','UserPromptSubmit','Interrupt'].includes(type)) return
  const turn = String(e.turn_id || '')
  if (!/^[a-zA-Z0-9_.:-]{0,128}$/.test(turn)) return
  const text = type === 'Stop' && typeof e.last_assistant_message === 'string' ?
    e.last_assistant_message.slice(0,32768) : ''
  return JSON.stringify({type, turn, text, session:session.toLowerCase()}) + '\n'
}
function send(line, attempt = 0) {
  const s = net.connect(pipe)
  let connected = false
  s.setTimeout(900, () => s.destroy())
  s.once('connect', () => { connected = true; s.end(line) })
  s.on('error', err => {
    if (test) console.error('pipe',err.code)
    if (connected || attempt >= 12 || !['ENOENT','EBUSY','ECONNREFUSED'].includes(err.code)) return
    if (!attempt && err.code !== 'EBUSY' && !test) {
      if (!fs.existsSync(path.join(__dirname,'enabled.flag')) ||
          JSON.parse(line).type === 'Interrupt') return
      const child = spawn(path.join(__dirname,'Ganyu.exe'), [], {
        cwd:__dirname, detached:true, windowsHide:true, stdio:'ignore'
      })
      child.on('error',()=>{})
      child.unref()
    }
    setTimeout(()=>send(line,attempt+1),115)
  })
}
if (require.main === module) {
  try {
    const input = JSON.parse(fs.readFileSync(0,'utf8').replace(/^\uFEFF/,''))
    if (input.hook_event_name==='Stop') process.stdout.write('{}\n')
    const line = packet(input)
    if (line) send(line)
  } catch (e) { if(test) console.error('input',e.name) }
} else module.exports = {packet,thread}
