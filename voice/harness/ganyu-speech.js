// Inlined after gesture.mjs. The existing try-on render loop owns animation.
// Only numeric controls and local resource counters enter this frame.
const demo = document.getElementById('demo')
const canvas = document.querySelector('#viewport canvas')
const loading = document.getElementById('loading')
const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
const sampleMotion = makeGestures()
const rest = {mode:'idle',mood:'neutral',mouth:0,form:0,nod:0,question:false}
let voice = rest, ready = false, lastPacket = -Infinity, activity = -Infinity
let lastSpeech = -Infinity, lastFrame = 0, thought = 0, attention = 0
const demoOn = () => demo?.getAttribute('aria-pressed') === 'true'
function claim(now) {
  activity = now
  if (demoOn()) demo.click()
}

const css = document.createElement('style')
css.textContent = `
#voice-cost {
  position:fixed; z-index:4; top:clamp(6px, 1.2vh, 14px); right:clamp(6px, 1.2vw, 14px);
  pointer-events:none; user-select:none; color:#e4eeff; background:rgba(22,36,63,.83);
  width:min(190px,calc(100vw - 12px)); padding:7px 10px; border:1px solid #d4ebff40;
  font:11px/1.5 "Segoe UI", "Microsoft YaHei UI", sans-serif; font-variant-numeric:tabular-nums;
  border-radius:12px; box-shadow:0 3px 14px #0713321c; white-space:nowrap;
}
#voice-cost[hidden]{display:none}
#voice-cost > div {display:flex; justify-content:space-between; gap:3px}
#voice-cost b {font-weight:600; color:#fff}
#voice-cost b::before{content:""; display:inline-block; width:6px; height:6px; margin:0 5px 1px 0;
  border-radius:50%; background:#aebfd6}
#voice-cost[data-mode=speaking] b::before{background:#90efdd}
#voice-cost[data-mode=thinking] b::before{background:#fcd3a3}
#voice-cost > div:first-child{border-bottom:1px solid #e1efff26; margin-bottom:3px; padding-bottom:3px}
@media(max-width:200px){#voice-cost{font-size:10px;padding:5px 6px}}
`
document.head.appendChild(css)
const hud = document.createElement('div')
hud.id = 'voice-cost'
hud.hidden = true
hud.setAttribute('aria-hidden','true')
hud.innerHTML = '<div><b></b><span></span></div><div><span></span><span></span></div><div><span></span><span></span></div>'
document.body.appendChild(hud)
const cells = hud.querySelectorAll('b,span')
const valid = n => Number.isFinite(n) && n >= 0
const pct = n => valid(n) ? Math.round(clamp(n,0,100))+'%' : '—'
const bytes = n => !valid(n) ? '—' : n >= 1073741824 ?
  (n/1073741824).toFixed(1)+' GB' : Math.round(n/1048576)+' MB'
const delay = n => !valid(n) || n===0 ? '—' : n >= 1000 ? (n/1000).toFixed(2)+' s' : Math.round(n)+' ms'
const labels = new Map([
  ['idle','待机'],['ready','就绪'],['standby','就绪'],['thinking','思考中'],
  ['starting','预热中'],['loading','合成中'],['preparing','准备中'],['speaking','朗读中'],
  ['playing','朗读中'],['done','已读完'],['error','语音异常'],['muted','已静音']
])
function updateMeter(m, mode) {
  if (m?.enabled !== true || ['off','offline','disabled','disconnected'].includes(m.state)) {
    hud.hidden = true
    return
  }
  const values = [
    '甘雨 · '+(m.state==='standby' && mode!=='idle' ? labels.get(mode) : labels.get(m.state) || labels.get(mode)), '首音 '+delay(m.firstMs),
    'CPU  '+pct(m.cpuPercent), '内存  '+bytes(m.ramBytes),
    'GPU  '+pct(m.gpuPercent), '显存  '+bytes(m.vramBytes)
  ]
  values.forEach((value,i) => {
    if (cells[i].textContent !== value) cells[i].textContent = value
  })
  if (hud.dataset.mode !== mode) hud.dataset.mode = mode
  hud.hidden = !ready
}

window.addEventListener('message', event => {
  if (event.source !== window.parent || !event.data) return
  const d = event.data
  const now = performance.now()
  if (d.type === 'dsh-ganyu-pointer') {
    if (!ready || !Number.isFinite(d.x) || !Number.isFinite(d.y)) return
    claim(now)
    canvas.dispatchEvent(new PointerEvent('pointermove', {clientX:d.x,clientY:d.y,bubbles:true}))
    return
  }
  if (d.type !== 'dsh-ganyu-voice' || !['idle','thinking','speaking','done'].includes(d.mode)) return
  const number = v => Number.isFinite(v) ? v : 0
  voice = {
    mode:d.mode,
    mood:['neutral','warm','focused'].includes(d.mood) ? d.mood : 'neutral',
    mouth:clamp(number(d.mouth)), form:clamp(number(d.form),-1,1),
    nod:clamp(number(d.nod)), question:d.question === true
  }
  lastPacket = now
  if (d.mode !== 'idle') claim(now)
  updateMeter(d.meter, d.mode)
})

window.__dshGanyuFrame = function frame(timestamp, pointerX, pointerY) {
  if (!ready) {
    if (!loading?.hidden || !canvas) return null
    document.querySelector('.bg[data-bg=clear]')?.click()
    document.getElementById('clean')?.click()
    ready = true
  }
  const now = performance.now()
  const age = Math.max(0,now-lastPacket)
  const expired = age >= (voice.mode==='speaking' ? 350 : 1650)
  if (expired && !hud.hidden) hud.hidden = true
  const state = expired ? rest : voice
  const speaking = state.mode==='speaking'
  const idle = state.mode==='idle'
  if (idle && !reduced && now-activity>15000 && !demoOn()) demo?.click()
  if (demoOn()) return null

  // A stalled sender must not freeze an open jaw. Release on jitter and
  // explicitly clear the try-on page's own smoothing buffer at 350 ms.
  const open = speaking ? state.mouth*(1-ease((age-145)/115)) : 0
  const dt = clamp((timestamp-lastFrame)*.001,0,.16)
  lastFrame = timestamp
  if (speaking) lastSpeech = now
  const thinking = state.mode==='thinking' && now-lastSpeech>.68*1000
  const focus = thinking || state.mood==='focused'
  thought += (+thinking-thought)*(1-Math.exp(-dt*6))
  attention += (+!idle-attention)*(1-Math.exp(-dt*7))
  const motion = sampleMotion({...state,mouth:open},timestamp*.001)
  const smile = thinking ? .09 : state.mode==='done' || state.mood==='warm' ? .74 :
    state.mood==='focused' ? .16 : speaking ? .45 : .34
  const soft = smile/.74
  const width = .46*soft
  const form = width+(state.form-width)*ease(open/.45)*.86
  const brow = .18*soft-(focus ? .17 : 0)+motion.brow
  const tilt = .23*thought+motion.tilt
  const follow = 1-.65*attention
  const radians = reduced ? 0 : Math.PI/180
  return {
    pitch:radians*(motion.pitch-3.1*thought+5*pointerY*follow),
    yaw:radians*(motion.yaw-4.8*thought+9*pointerX*follow),
    roll:radians*(motion.roll+3.8*thought-3*pointerX*follow+.65*Math.sin(timestamp*.00104)),
    lookX:clamp(motion.gazeX-.31*thought+pointerX*.85*follow,-1,1),
    lookY:clamp(motion.gazeY+.31*thought-pointerY*.85*follow,-1,1),
    blinkLeft:motion.blink, blinkRight:motion.blink,
    face:[brow,form,open,smile],
    brows:[0,0,0,0,brow+tilt,brow-tilt,focus ? .16 : 0],
    flush:expired && voice.mode==='speaking'
  }
}
