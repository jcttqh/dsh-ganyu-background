// Self-contained companion renderer. The host owns the clock and the audio.
// No camera, microphone, text, timers or animation loop are needed here.
import { Scene, WebGLRenderer, OrthographicCamera, MathUtils, ShaderChunk } from "three"
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js"
import { VRMLoaderPlugin } from "@pixiv/three-vrm"
import { makePhysics } from "./motion.js"
import { makeGestures } from "./gesture.mjs"

const { clamp, damp, smoothstep, degToRad:rad } = MathUtils
const { sin, max, abs } = Math
const soft = { brow:.18, form:.46, smile:.74 } // approved 2.8 expression
const grid = []
for(let b=0;b<3;b++) for(let f=0;f<3;f++) for(let o=0;o<3;o++){
  const key = "m"+b+f+o
  if(key!=="m110") grid.push({key,b,f,o})
}

function face(em, cheeks, brow, tilt, furrow, form, open, smile, blink){
  // Use the same morph lattice as the try-on page, preserving the rest share.
  const weight = d=>max(0,1-abs(d))
  for(const {key,b,f,o} of grid){
    em.setValue(key,weight(brow+1-b)*weight(form+1-f)*weight(2*open-o))
  }
  em.setValue("smileLift",smile)
  em.setValue("browFurrow",furrow)
  for(const side of ["Left","Right"]){
    const arch = brow+(side==="Left"?tilt:-tilt)
    em.setValue("browUp"+side,max(0,arch)*(1-.12*smile))
    em.setValue("browDown"+side,max(0,-arch)*(1-.12*furrow))
    em.setValue("blink"+side,blink)
    em.setValue("smileBlink"+side,smile*blink)
  }
  for(const mat of cheeks) mat.opacity=.77*smoothstep(smile,0,.8)+.23*smile
}

window.createGanyu = async function(bytes, size=384){
  const canvas=document.getElementById("actor")
  const opts={alpha:true,preserveDrawingBuffer:true}
  const context=canvas.getContext("webgl2",{...opts,antialias:true}) || canvas.getContext("webgl2",opts)
  if(!context) throw Error("WEBGL2_UNAVAILABLE")
  const renderer=new WebGLRenderer({canvas,context,alpha:true})
  renderer.setClearColor(0,0)
  renderer.setSize(size,size,false)
  const scene=new Scene(), camera=new OrthographicCamera(-.51,.51,.51,-.51,.01,20)
  camera.position.set(0,1.435,4)
  const loader=new GLTFLoader()
  loader.register(parser=>new VRMLoaderPlugin(parser))
  const {userData:{vrm}}=await loader.parseAsync(bytes,"")
  const head=vrm.humanoid.getNormalizedBoneNode("head")
  const neck=vrm.humanoid.getNormalizedBoneNode("neck")
  const em=vrm.expressionManager, cheeks=new Set()
  const physics=makePhysics(), gestures=makeGestures()
  vrm.scene.traverse(obj=>{
    if(!obj.isMesh) return
    obj.frustumCulled=false
    const mat=obj.material
    if(mat.name.startsWith("Cheek Veil")){
      mat.transparent=true
      mat.depthWrite=false
      mat.forceSinglePass=true
      cheeks.add(mat)
    }
    // Feather the portrait's lower crop in premultiplied output space.
    // This avoids a second render target and a CPU readback for masking.
    mat.onBeforeCompile=shader=>{
      // Thin strands and lash strokes can be smaller than a single pixel.
      // Sample vertex paint inside the covered area, never past the edge.
      for(const stage of ["vertex","fragment"]){
        const chunk="color_pars_"+stage
        shader[stage+"Shader"]=shader[stage+"Shader"].replace("#include <"+chunk+">",
          ShaderChunk[chunk].replace("varying vec4 vColor","centroid varying vec4 vColor"))
      }
      const end="#include <dithering_fragment>"
      shader.fragmentShader=shader.fragmentShader.replace(end,
        end+"\n gl_FragColor *= smoothstep(0.003,0.155,gl_FragCoord.y/"+canvas.height.toFixed(1)+");")
    }
  })
  scene.add(vrm.scene)
  let previous,lastSpeech=-100,smile=0,think=0,focus=0
  return function render(state={},t=0){
    const {mode="idle",mood="neutral",mouth=0,form=0}=state
    const init=previous==null||previous>t||t-previous>.85
    const dt=init?1/30:clamp(t-previous,0,.16)
    previous=t
    if(init) lastSpeech=-100
    const motion=gestures(state,t)
    const mix=(value,target,rate=7)=>init?target:damp(value,target,rate,dt)
    const speaking=mode==="speaking", done=mode==="done"
    if(speaking) lastSpeech=t
    // A short synthesis gap between sentences should not reset the expression.
    const thinking=mode==="thinking" && t-lastSpeech>.68
    think=mix(think,+thinking)
    focus=mix(focus,+(mood==="focused"||thinking))
    const warmth=thinking ? .09 : done||mood==="warm" ? soft.smile
      : mood==="focused" ? .16 : speaking ? .45 : .34
    smile=mix(smile,warmth)
    const open=speaking?clamp(mouth,0,1):0
    const width=MathUtils.lerp(soft.form*smile/soft.smile,clamp(form,-1,1),smoothstep(open,0,.45)*.86)
    const brow=soft.brow*smile/soft.smile-.17*focus+motion.brow
    face(em,cheeks,brow,.23*think+motion.tilt,.16*focus,width,open,smile,motion.blink)

    const breath=sin(t*1.88)
    const pitch=.55*breath-3.1*think+motion.pitch
    const yaw=-.75+.7*sin(t*.91)-4.8*think+motion.yaw
    const roll=.65*sin(t*1.04)+3.8*think+motion.roll
    const pose=head.rotation
    pose.set(mix(pose.x,rad(clamp(pitch,-6,6)),14),mix(pose.y,rad(clamp(yaw,-7.5,7.5)),10),mix(pose.z,rad(clamp(roll,-6,6)),10),"YXZ")
    // A small, slower neck response makes phrasing legible at desktop size.
    // Leave the collar and shoulders out of the head rotations.
    if(neck){
      const n=neck.rotation
      n.set(mix(n.x,rad(clamp(motion.pitch*.29,-1.1,1.45)),9),
        mix(n.y,rad(motion.yaw*.25),7),mix(n.z,rad(clamp(motion.roll*.32,-1.45,1.45)),8),"YXZ")
    }
    vrm.scene.position.y=mix(vrm.scene.position.y,
      .005*breath-.00155*clamp(motion.pitch,-1.25,4.3),12)
    vrm.humanoid.update()
    physics(em,pose,breath,dt,!init)
    const x=-.065+motion.gazeX-.31*think
    const y=motion.gazeY+.31*think
    em.setValue("lookLeft",max(0,x))
    em.setValue("lookRight",max(0,-x))
    em.setValue("lookUp",max(0,y))
    em.setValue("lookDown",max(0,-y))
    em.update()
    renderer.render(scene,camera)
  }
}
