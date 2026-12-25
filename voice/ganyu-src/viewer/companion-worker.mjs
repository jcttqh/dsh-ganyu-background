// UTF-8 line protocol: READY, then one bare base64 PNG per JSON command.
// The parent owns scheduling. Never log commands, exceptions or page output.
import { readFile } from "node:fs/promises"
import { createInterface } from "node:readline"
import { fileURLToPath } from "node:url"
import { performance } from "node:perf_hooks"

const local = file => fileURLToPath(new URL(file,import.meta.url))
const size=336
let browser, input, failed=false, finishing=false, stage="startup"

// Disable inherited Playwright wire tracing before loading its modules.
delete process.env.DEBUG
delete process.env.PWDEBUG

function interrupt(){
  if(finishing) return
  failed=true
  input?.close()
  process.stdin.destroy()
}
process.stdout.on("error",interrupt)
process.stdin.on("error",interrupt)
function send(line){
  return new Promise((resolve,reject)=>{
    process.stdout.write(line+"\n","ascii",error=>error ? reject(error) : resolve())
  })
}

function parse(line){
  if(line.length>2048) throw Error()
  // .NET Framework's redirected StandardInput can prepend a UTF-8 BOM.
  // trim() removes that U+FEFF without altering JSON string values.
  const {mode="idle",mouth=0,form=0,mood="neutral",nod=0,question=false}=JSON.parse(line.trim())
  if(!["idle","thinking","speaking","done"].includes(mode)
      || !["neutral","warm","focused"].includes(mood)
      || ![mouth,form,nod].every(Number.isFinite) || typeof question!=="boolean") throw Error()
  return {mode,mouth,form,mood,nod,question}
}

try{
  const { chromium }=await import("../tracking/node_modules/playwright-core/index.mjs")
  const { build }=await import("esbuild")
  stage="assets"
  const [model,{outputFiles:[bundle]}]=await Promise.all([
    readFile(local("../../甘雨-五官联动版/甘雨.vrm"),"base64"),
    build({entryPoints:[local("./companion.js")],write:false,bundle:true,minify:true,
      format:"iife",platform:"browser",logLevel:"silent"})
  ])

  stage="browser"
  const options={headless:true,args:["--disable-background-networking","--mute-audio","--enable-unsafe-swiftshader"]}
  browser=await chromium.launch({...options,channel:"chrome"})
    .catch(()=>chromium.launch({...options,channel:"msedge"}))
  browser.on("disconnected",interrupt)
  const context=await browser.newContext({offline:true,permissions:[],serviceWorkers:"block",
    viewport:{width:size,height:size}})
  await context.route(/^https?:/,r=>r.abort())
  const page=await context.newPage()
  page.on("crash",interrupt)
  page.on("pageerror",interrupt)

  stage="renderer"
  await page.setContent('<canvas id="actor"></canvas>')
  await page.addScriptTag({content:bundle.text})
  await page.evaluate(async ({model,size})=>{
    const bytes=Uint8Array.from(atob(model),ch=>ch.charCodeAt(0)).buffer
    const canvas=document.getElementById("actor")
    const render=await window.createGanyu(bytes,size)
    const gl=canvas.getContext("webgl2")
    window.draw=({state,t})=>{
      if(gl.isContextLost()) throw Error()
      render(state,t)
      return canvas.toDataURL("image/png").slice("data:image/png;base64,".length)
    }
    // Compile shaders before READY so the first lip-sync frame is responsive.
    if(!window.draw({state:{},t:0}).startsWith("iVBOR")) throw Error()
  },{model,size})
  if(failed) throw Error()

  stage="pipe"
  const epoch=performance.now()
  await send("READY")
  input=createInterface({input:process.stdin,crlfDelay:Infinity,terminal:false})
  for await(const line of input){
    if(failed) break
    stage="state"
    const state=parse(line)
    const t=(performance.now()-epoch)*.001
    stage="frame"
    const png=await page.evaluate(args=>window.draw(args),{state,t})
    if(!png.startsWith("iVBOR")) throw Error()
    stage="pipe"
    await send(png)
  }
}catch{
  failed=true
}finally{
  finishing=true
  input?.close()
  process.stdin.destroy()
  try{await browser?.close()}catch{failed=true}
  if(failed){
    process.stderr.write("Ganyu worker stopped ("+stage+").\n")
    process.exitCode=1
  }
}
