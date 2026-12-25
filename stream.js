function connectGanyu(ctx, frames) {
  let active = false, stopped = false, online = false, retries = 0
  let client, stream, retry, chain, lastPacket, watchdog, generation = 0
  const idle = {type:'dsh-ganyu-voice', mode:'idle', mood:'neutral', mouth:0, form:0, nod:0, meter:null}
  function paint(data) {
    for (const frame of frames) {
      if (frame.isConnected) frame.contentWindow?.postMessage(data, '*')
    }
  }
  function post(route, body, signal) {
    return fetch('api/localGanyu/' + route, {
      method:'POST', headers:{'Content-Type':'application/json'}, cache:'no-store',
      body: JSON.stringify(body), signal
    })
  }
  function update(event) {
    if (event.type === 'Focus') {
      generation++
      active = event.active
      paint(idle)
    }
    if (!online || stopped || (!active && event.type !== 'Focus')) return
    const id=client, serial=generation, session=stream
    // Preserve START -> STOP order even when they arrive in one event batch.
    chain = chain.then(async () => {
      if (stopped || session.signal.aborted || serial !== generation) return
      const cut = new AbortController()
      const timer = setTimeout(() => cut.abort(), 1800)
      try {
        const r = await post('voice', {client:id, ...event}, cut.signal)
        if (!r.ok || !(await r.json()).ok) throw Error('unavailable')
      } catch {
        if (!stopped && session === stream) session.abort()
      } finally { clearTimeout(timer) }
    })
  }
  const release=watchGanyu(ctx,update)
  async function start() {
    const bytes = crypto.getRandomValues(new Uint32Array(4))
    client = Array.from(bytes, n=>n.toString(16).padStart(8,'0')).join('')
    stream = new AbortController()
    const session = stream
    chain=Promise.resolve()
    lastPacket=performance.now()
    watchdog=setInterval(()=>{
      if (performance.now()-lastPacket>(online?48000:7500)) session.abort()
    },2500)
    try {
      const r = await post('frames',{client},session.signal)
      if (!r.ok || !r.body || !(r.headers.get('content-type')||'').includes('application/x-ndjson')) return
      const reader = r.body.getReader(), dec = new TextDecoder()
      let buffer='', previousRow='', previousAt=-100
      while (!stopped && !session.signal.aborted) {
        const {value,done} = await reader.read()
        if (done || stopped || session.signal.aborted) break
        lastPacket=performance.now()
        const rows=(buffer + dec.decode(value,{stream:true})).split('\n')
        buffer=rows.pop()
        if (buffer.length>65536) break
        let pose
        for (const row of rows) {
          if (!row || row.length>65536) continue
          // Also tolerate older running hosts with a re-entrant stream pull.
          if (row===previousRow && lastPacket-previousAt<12) continue
          previousRow=row
          previousAt=lastPacket
          const data = JSON.parse(row)
          if (data.type==='ready' && !online) {
            retries=0
            online=true
            update({type:'Focus',active})
          }
          if (data.type==='dsh-ganyu-voice') pose=data
        }
        // Keep a visible, unfocused window in sync. After a suspended renderer
        // resumes, send only the newest frame from each batch.
        if (pose && online && active) paint(pose)
      }
    } catch { /* App or host restarted. Restore focus only, never old speech. */ }
    finally {
      online=false
      session.abort()
      clearInterval(watchdog)
      paint(idle)
      if (!stopped) retry=setTimeout(start,Math.min(10000,350*2**Math.min(retries++,5)))
    }
  }
  start()
  return () => {
    stopped=true
    clearTimeout(retry)
    clearInterval(watchdog)
    release()
    stream?.abort()
    paint(idle)
  }
}
