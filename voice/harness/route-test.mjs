// Real duplex Windows pipe, same routing and playback clock, mock PCM, no external traffic or sound.
import {spawn} from 'node:child_process'
import {fileURLToPath} from 'node:url'
import {readFileSync,writeFileSync} from 'node:fs'
import {createInterface} from 'node:readline'
import {setTimeout as wait} from 'node:timers/promises'
import {randomUUID} from 'node:crypto'
import vm from 'node:vm'
import assert from 'node:assert/strict'
const read=f=>readFileSync(new URL('../../'+f,import.meta.url),'utf8')
const pipe='GanyuVoice-Test-'+randomUUID()
const src=read('index.js').replace('GanyuVoice-Harness-v1',pipe).replace('function launchIfEnabled() {','function launchIfEnabled() { return;')
const host=await import('data:text/javascript;base64,'+Buffer.from(src).toString('base64'))
const sample=process.argv.includes('--sample')
const child=spawn(fileURLToPath(new URL('../RouteTest.exe',import.meta.url)),sample?[pipe,'--sample']:[pipe],{windowsHide:true,stdio:['pipe','pipe','inherit']})
const out=createInterface({input:child.stdout})[Symbol.asyncIterator]()
const ask=async(cmd='state')=>{
  child.stdin.write(cmd+'\n')
  const {value,done}=await out.next()
  if(done)throw Error('fixture exited')
  return JSON.parse(value)
}
const until=async(label,check)=>{
  let s
  for(let i=0;i<200;i++){s=await ask();if(check(s))return s;await wait(18)}
  throw Error(label+' '+JSON.stringify(s))
}
const routes={}, disposers=[]
host.apply({connection:{fetch:{register(r){routes[r.path]=r.fetch}}},effect(f){disposers.push(f())}})
function observable(val) {
 const keys=new Set()
 return {subscribe(f){keys.add(f);return()=>keys.delete(f)},getSnapshot(){return val},publish(v){val=v;for (const f of keys)f()}}
}
const current=observable({key:'test-a'}), source=observable({revision:0})
const ctx={uiSession:{adapter:{current}},sessions:{binding(sessionId){return{sessionId,eventSource:source}}}}
const win=new EventTarget(),doc=new EventTarget()
let focused=true
doc.hasFocus=()=>focused
doc.visibilityState='visible'
const env={window:win,document:doc,performance,crypto,TextDecoder,AbortController,setInterval,clearInterval,setTimeout,clearTimeout,
  fetch:async (path,init)=>routes['/'+path](new Request('http://local.test/'+path,init))}
const {connectGanyu}=vm.runInNewContext(read('events.js')+'\n'+read('stream.js')+'\n;({connectGanyu})',env)
const poses=[]
const dispose=connectGanyu(ctx,new Set([{isConnected:true,contentWindow:{postMessage(v){poses.push({...JSON.parse(JSON.stringify(v)),ms:performance.now()})}}}]))
const feed=(...entries)=>source.publish({revision:source.getSnapshot().revision+1,change:{kind:'append',entries}})
const row=(type,turn,data={})=>({type:'event',event:{type,data:{turn,...data}}})
const start=n=>row('turn/start',n)
const final=n=>[row('assistant/message',n,{step:0,message:{content:[{type:'text',text:'你好，今天辛苦啦。'}]}}),row('turn/end',n,{reason:{kind:'completed'}})]
if(sample)try{
  await until('focus',s=>s.focused&&s.frames>=1)
  feed(start(1))
  await until('start',s=>s.mode==='thinking')
  feed(...final(1))
  await until('reading',s=>s.played===1)
  await wait(10600)
  const status=await until('completed',s=>s.mode==='done'&&poses.some(p=>p.mode==='done'))
  const audio=poses.filter(p=>p.mode==='speaking')
  const points=audio.map(p=>[Math.round(p.ms-audio[0].ms),...['mouth','form','nod'].map(k=>+p[k].toFixed(3))])
  const duration=poses.find(p=>p.mode==='done').ms-audio[0].ms
  const open=audio.filter(p=>p.mouth>.18).length
  console.log({frames:points.length,open,durationMs:Math.round(duration),lastPose:poses.at(-1).mouth,worker:status.worker})
  assert(duration>11100&&duration<11400&&points.length>160&&points.length<300&&open>60&&open<points.length&&poses.at(-1).mouth===0)
  writeFileSync(new URL('sample-frames.json',import.meta.url),JSON.stringify(points))
}finally{
  dispose()
  for(const f of disposers)f()
  child.stdin.end('quit\n')
}
else try {
  await until('focus',s=>s.focused&&s.frames>=1)
  feed(start(1))
  await until('start',s=>s.mode==='thinking')
  feed(...final(1))
  const s1=await until('lips',s=>s.played===1 && s.mouth>=4&&poses.some(p=>p.mode==='speaking'&&p.mouth>.18&&p.meter?.enabled&&p.nod>.01))
  assert(s1.worker>0)
  assert(!JSON.stringify(poses).includes('你好'))
  focused=false;win.dispatchEvent(new Event('blur'))
  doc.visibilityState='hidden';doc.dispatchEvent(new Event('visibilitychange'))
  const same=await ask('codex')
  assert.equal(same.owner,'harness');assert(same.busy)
  const incoming=await ask('start/c1')
  assert.equal(incoming.owner,'harness');assert(incoming.busy)
  await ask('reply/c1')
  const c=await until('Codex takes over',s=>s.owner==='codex'&&s.mode==='speaking'&&s.played===2)
  assert.equal(c.worker,s1.worker)
  assert.equal((await ask('other')).busy,true)
  feed(start(2))
  const still=await until('background prompt',s=>s.count>=3)
  assert.equal(still.owner,'codex');assert(still.busy)
  feed(...final(2))
  await until('background Harness takes over',s=>s.owner==='harness'&&s.played===3)
  await ask('reply/c1') // duplicate from another Codex event feed
  await ask('stop/c1') // late interrupt from other source
  assert.equal((await ask()).owner,'harness')
  await ask('reply/c2')
  await until('Codex in background',s=>s.owner==='codex'&&s.played===4)
  current.publish({key:'test-b'})
  await wait(85)
  assert.equal((await ask()).owner,'codex')
  feed(start(1),...final(1))
  await until('new session',s=>s.owner==='harness'&&s.played===5)
  current.publish({key:'test-c'})
  await until('session change',s=>s.mode==='idle'&&!s.busy)
  feed(start(1),...final(1))
  await until('new binding',s=>s.owner==='harness'&&s.played===6)
  feed(start(2))
  await until('same-side prompt',s=>s.mode==='thinking'&&!s.busy)
  feed(...final(2))
  await until('return',s=>s.owner==='harness'&&s.played===7)
  focused=true;win.dispatchEvent(new Event('focus'))
  doc.visibilityState='visible';doc.dispatchEvent(new Event('visibilitychange'))
  assert.equal((await ask('harness')).busy,true)
  await ask('mute')
  feed(start(3),...final(3))
  await until('mute',s=>s.mode==='done'&&s.played===7)
  await ask('unmute')
  feed(start(4),...final(4))
  const s=await until('complete',s=>s.mode==='done'&&s.played===8&&poses.some(p=>p.mode==='done'&&p.mouth===0))
  assert.equal(s.worker,s1.worker)
  feed(start(5),...final(5))
  await until('disconnect',s=>s.played===9)
  dispose()
  await until('disconnected',s=>!s.ready&&!s.busy&&s.owner==='none')
  console.log('PASS newest reply wins in both directions, background, blur, mute, session switch, same worker, frames='+s.frames+' open='+s.mouth)
}finally{
 dispose()
 for(const f of disposers)f()
 child.stdin.end('quit\n')
}
