// Positions in degrees, time in audio-clock seconds. No text, audio buffers or
// timers: each call advances the pose from the existing lip-sync measurements.
const clamp=(x,lo=0,hi=1)=>Math.min(hi,Math.max(lo,x))
const ease=x=>{ x=clamp(x); return x*x*(3-2*x) }
const pulse=(x,peak,end)=>ease(x/peak)*(1-ease((x-peak)/(end-peak)))

export function makeGestures(seed=0x1b85ae){
  // Reproducible variation, independent of frame rate. Only sample at events.
  const random=()=>((seed=(Math.imul(seed,1664525)+1013904223)>>>0)/4294967296)
  const side=()=>random()<.5?-1:1
  let last, mode, started, nextBlink, blinkStart=-100, blinkEnd=.25
  let nextLook, lookX=0, lookY=0, gazeX=0, gazeY=0
  let energy=0, baseline=.24, quiet=0, paused=false, heard=false
  let accent=-100, strength=0, nodWeight=1, duration=.7, nextAccent=0, nextTurn=0
  let yaw=0, roll=0, turn=0, lean=0, sign=1, questioning=false, lastQuestion=-100
  let q=0, qSide=1, endQuestion=false

  return function sample(state={},t=0){
    const {mode:now="idle",mood="neutral",mouth=0,question=false,nod=0}=state
    const speaking=now==="speaking", done=now==="done"
    const reset=last==null || t<last || t-last>.85
    const dt=reset?0:clamp(t-last,0,.16)
    const follow=(a,b,k)=>a+(b-a)*(1-Math.exp(-k*dt))
    last=t
    if(reset){
      mode=null
      accent=blinkStart=lastQuestion=-100
      nextBlink=t+1.75+1.7*random()
      nextLook=t+.9+random()
      q=yaw=roll=turn=lean=lookX=lookY=gazeX=gazeY=0
      questioning=false
    }
    if(now!==mode){
      endQuestion=done && (questioning || t-lastQuestion<.58)
      mode=now
      started=t
      quiet=energy=0
      paused=heard=false
      baseline=.24
      nextAccent=t+.82 // The host already supplies an opening nod.
      accent=-100
      turn=lean=lookX=lookY=0
      nextLook=t+1.2+1.45*random()
      if(speaking){
        sign=side()
        turn=sign*(1.8+1.8*random())
        lean=-sign*(.8+1.1*random())
        nextTurn=t+1.45
      }
    }
    const elapsed=t-started
    if(speaking && question){
      if(!questioning && t-lastQuestion>.62) qSide=roll<-.4?-1:roll>.4?1:side()
      lastQuestion=t
    }
    questioning=speaking && question
    const ask=questioning || (done && endQuestion && elapsed<.48)
    q=follow(q,+ask,ask?4.4:3.8)

    // Compare the fast mouth envelope to the speaker's recent level. A vowel
    // held at constant volume cannot keep triggering nods.
    const open=speaking?clamp(mouth):0
    const before=energy
    energy=follow(energy,open,open>energy?20:10)
    baseline=follow(baseline,energy,1.55)
    const resume=paused && open>.23
    if(open>.2) heard=true
    quiet=open<.13?quiet+dt:0
    if(speaking && heard && !paused && quiet>.18){
      paused=true
      turn*=.36
      lean*=.45
      lookX=questioning?0:side()*(.1+.09*random())
      lookY=questioning ? .055 : -.08
      nextLook=t+1.3
      if(nextBlink-t<1.22 && !questioning) nextBlink=Math.min(nextBlink,t+.045)
    }
    if(resume){
      paused=false
      lookX=lookY=0
      nextLook=t+1.2+random()
    }
    const stressed=energy>Math.max(.32,baseline+.105) && energy-before>.55*dt
    if(speaking && t>=nextAccent && (stressed || resume)){
      accent=t
      strength=clamp(.42+.54*(energy-baseline)+.18*random(),.44,.95)
      duration=.56+.24*random()
      nextAccent=t+1.12+.98*random()
      nodWeight=1
      if(t>=nextTurn){
        // Some stresses draw a glance and a turn instead of another full nod.
        if(!resume && random()<.56) nodWeight=.24
        sign=random()<.78?-sign:sign
        turn=sign*(2.4+2.6*random())
        lean=sign*(random()<.66?-1:1)*(1.35+1.55*random())
        nextTurn=t+1.85+random()
      }
    }
    // A brief anticipatory lift of the eyebrows leads a softer, longer dip.
    const age=(t-accent)/duration
    const lift=pulse(age,.21,.75)*strength
    const beat=(pulse(age,.39,.92)-.13*pulse(age-.6,.29,.57))*strength*nodWeight
    const finish=done?pulse(elapsed,.34,.93)*(endQuestion ? .18 : .84):0
    const dip=clamp(Math.max(speaking?clamp(nod):0,finish)+beat,-.2,1)
    const weight=mood==="focused" ? .83 : mood==="warm" ? 1.08 : 1
    yaw=follow(yaw,turn,4.15)
    roll=follow(roll,lean,3.65)
    const offset=roll*(1-.77*q)+q*qSide*(3.95+(paused ? .55 : 0))
    const pitch=4.35*dip*(1-.62*q)*weight-1.6*q+.75*energy

    // The eyes lead a turn and return to the listener. Give full closure
    // enough time to be sampled even at the lower idle frame rate.
    if(t>=nextLook && !paused){
      lookX=side()*(.045+random()*.115)
      lookY=(random()-.5)*.12
      nextLook=t+1.3+random()*2.2
    }
    gazeX=follow(gazeX,lookX*(1-.6*q)-yaw*.022,15)
    gazeY=follow(gazeY,lookY+.048*q-.085*dip,13)
    if(t>=nextBlink){
      blinkStart=t
      blinkEnd=(speaking ? .235 : .29)+.025*random()
      nextBlink=t+2.8+3.1*random()
    }
    const u=t-blinkStart
    const blink=ease(u/.062)*(1-ease((u-blinkEnd+.115)/.115))
    return {
      pitch, yaw:yaw*(1-.38*q), roll:offset-.72*dip,
      brow:.14*lift+.115*q+.045*energy, tilt:.11*q*qSide+.052*sign*lift,
      gazeX, gazeY, blink
    }
  }
}
