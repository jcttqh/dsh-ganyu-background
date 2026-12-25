// In the portrait's rest space, image right is the character's left.
// Track the moving attachment point with a damped mass. The relative
// displacement is the follow-through. Gravity acts only on a tilted head.
const clip = (x,min=-1,max=1)=>Math.max(min,Math.min(max,x))
function pendulum(w,z){
  let x=0,v=0,last=0
  return (base,gravity,dt,on)=>{
    const target=base+gravity
    if(!on){
      x=last=base
      v=0
      return 0
    }
    // Integrate even short frames in equally sized steps. Interpolate the
    // attachment point to avoid larger kicks on slower computers.
    const n=Math.ceil(dt*180),h=dt/n
    for(let i=1;i<=n;i++){
      const u=last+(target-last)*i/n
      v+=h*(w*w*(u-x)-2*z*w*v)
      x+=v*h
    }
    last=target
    const d=x-base
    if(Math.abs(d)<.003 && Math.abs(v)<.04 && Math.abs(gravity)<.002) return 0
    return clip(d)
  }
}
export function makePhysics(){
  const hair=pendulum(12.5,.54), fringe=pendulum(19,.55)
  const charm=pendulum(10.7,.47), lift=pendulum(14,.57)
  return (em,pose,breath,dt,on)=>{
    const {x:pitch,y:yaw,z:roll}=pose
    const lateral=hair(yaw*6.4-roll*3.4,-roll*2.3+.103*breath,dt,on)
    const up=lift(-pitch*8,.13*breath,dt,on)
    const fore=fringe(yaw*8.2-roll*5,-roll*1.55-.125*breath,dt,on)
    const bell=charm(yaw*4.7-roll*4.5,-roll*2.1+.064*breath,dt,on)
    const pair=(pos,neg,v)=>{
      em.setValue(pos,Math.max(0,v))
      em.setValue(neg,Math.max(0,-v))
    }
    pair("hairLeft","hairRight",lateral*(1-.25*Math.abs(up)))
    pair("hairUp","hairDown",up*(1-.25*Math.abs(lateral)))
    pair("fringeLeft","fringeRight",fore)
    pair("charmLeft","charmRight",bell)
  }
}
// Head yaw/pitch/roll in degrees, signed left/right brow and contraction.
const beats=[
  [0,0,0,0,0,0,0],
  [.52,  1,1,-.4,-.15,-.18,.2],
  [1.11, 6,2,-3,-.7,-.63,.78],
  [1.42, 6,2,-3,-.54,-.42,.58],
  [1.87,-7,-2,4, .96,-.23,.06],
  [2.38,-8,-1,5, .89,-.11,0],
  [2.89,0,1,0,.03,.05,0],
  [3.75,0,0,0,.18,.18,0],
  [4.84,0,0,0,.22,.21,0],
  [5.65,4,1,-2,.15,.26,0],
  [6.35,8,-3,-5,-.15,.94,0],
  [6.78,8,-2,-5,-.1,.85,0],
  [7.23,0,.5,0,.06,.06,0],
  [7.89,0,0,0,0,0,0]
]
export function gestureAt(t){
  const i=beats.findIndex(a=>a[0]>t)
  if(i<1) return beats[0]
  const a=beats[i-1],b=beats[i],s=clip((t-a[0])/(b[0]-a[0]),0,1)
  return a.map((v,k)=>v+(b[k]-v)*s*s*(3-2*s))
}
