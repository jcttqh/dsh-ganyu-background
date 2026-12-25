// Run with node test-ganyu-speech.mjs. Uses no client, microphone, GPU or network.
import assert from 'node:assert/strict'
import {runInNewContext} from 'node:vm'
import {buildGanyuBackground} from './build-ganyu-background.mjs'

const stub = '<html><head></head><body><script>o=s?.x||0,l=s?.y||0;mc=Ji(mc,r?1:0,6,e);QE(Z,e),eT(i,u,e);</script></body></html>'
const built = buildGanyuBackground(stub)
assert.match(built,/window\.__dshGanyuFrame\?\.\(n,o,l\)/)
assert.match(built,/QE\(dshVoice\?\.face\?\?Z,e\)/)
assert.throws(()=>buildGanyuBackground(stub.replace('QE(Z,e)','X()')),/Unexpected Ganyu/)
const boot = built.match(/<script data-dsh-ganyu-boot>([\s\S]*?)<\/script>/)[1]
let now=0, demo=false, clean=false, clear=false, pointer, hud, onMessage
const cells=Array.from({length:6},()=>({textContent:''}))
const canvas={dispatchEvent(e){pointer=e}}
const ids={
  loading:{hidden:true},
  demo:{click(){demo=!demo}, getAttribute(){return String(demo)}},
  clean:{click(){clean=true}}
}
const document={
  getElementById(id){return ids[id]},
  querySelector(selector){return selector==='#viewport canvas'?canvas:{click(){clear=true}}},
  createElement(){return {dataset:{},setAttribute(){},querySelectorAll(){return cells}}},
  head:{appendChild(){}},body:{appendChild(el){hud=el}}
}
const window={
  parent:{},matchMedia(){return {matches:false}},
  addEventListener(kind,fn){if(kind==='message')onMessage=fn}
}
class PointerEvent { constructor(type,data){ Object.assign(this,{type},data) } }
runInNewContext(boot,{window,document,performance:{now:()=>now},PointerEvent})
const frame=(step=16,x=0,y=0)=>{now+=step;return window.__dshGanyuFrame(now,x,y)}
const send=(props,source=window.parent)=>onMessage({source,data:{type:'dsh-ganyu-voice',...props}})
assert.equal(frame(),null)
assert.ok(clean && clear && demo && hud.hidden)
send({mode:'speaking',mouth:1},{})
send({type:'dsh-ganyu-pointer',x:5,y:3},{})
assert.ok(demo && !pointer)
send({type:'dsh-ganyu-pointer',x:42,y:61})
assert.ok(!demo && pointer.clientX===42 && pointer.clientY===61)
assert.ok(frame(16,.8,.3).yaw>.09)
const meter={enabled:true,state:'playing',ramBytes:104857600,vramBytes:2147483648,
  gpuPercent:73.2,cpuPercent:4.4,firstMs:157}
const speech={mode:'speaking',mood:'warm',mouth:.72,form:-.5,nod:.35,question:true,meter}
for(let i=0;i<430;i++){
  send(speech)
  const pose=frame(40)
  assert.ok(!demo && pose.face[2]===.72 && pose.face[3]===.74)
  if(i===200)assert.ok(Math.abs(pose.roll)>.042 && pose.brows[4]!==pose.brows[5])
}
assert.ok(!hud.hidden && cells[1].textContent.includes('157 ms') &&
  cells[3].textContent.includes('100 MB') && cells[5].textContent.includes('2.0 GB'))
const lost=frame(310)
assert.ok(lost.flush && lost.face[2]===0 && hud.hidden)
send({mode:'thinking',meter:{...meter,enabled:false}})
assert.ok(frame(500).pitch<0 && hud.hidden)
send({mode:'speaking',mouth:9,form:-10,meter})
assert.equal(frame().face[2],1)
send({mode:'done',meter:null})
assert.ok(frame().face[2]===0 && hud.hidden)
send({mode:'idle',meter})
assert.equal(frame(500).face[2],0)
assert.ok(!hud.hidden)
frame(1800)
assert.ok(hud.hidden)
assert.equal(frame(15000),null)
assert.ok(demo)
console.log('PASS isolated iframe voice, pointer, 17 s speaking, question, meter, timeout and idle showcase')
