// Build animated-background/background.html from the user's Ganyu try-on page.
// Keeps the page's own rendering script/model; strips unused face-capture payloads
// and adds a local animation input to the existing full-bleed transparent stage.
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const src = process.argv[2]
const out = join(here, '..', '..', 'background.html')

// --- strip unused MediaPipe face-capture payloads (camera stays off) ---
function stripScriptById(source, id) {
  const open = '<script type="application/octet-stream" id="' + id + '">'
  const start = source.indexOf(open)
  if (start < 0) return source
  const end = source.indexOf('</script>', start + open.length)
  if (end < 0) return source
  let stop = end + '</script>'.length
  while (source[stop] === '\r' || source[stop] === '\n') stop++
  return source.slice(0, start) + source.slice(stop)
}

// Do not silently emit a half-patched background if a later try-on build
// renames the frame locals. Only the two checked adapter points are changed.
function patchOnce(source, marker, value) {
  const start = source.indexOf(marker)
  if (start < 0 || source.indexOf(marker, start + marker.length) >= 0) {
    throw new Error('Unexpected Ganyu renderer version at ' + marker)
  }
  return source.slice(0, start) + value + source.slice(start + marker.length)
}

export function buildGanyuBackground(html) {
for (const id of ['mp-loader', 'mp-wasm', 'mp-model', 'mp-worker']) html = stripScriptById(html, id)

// The tiny bootstrap that defines window.startTracking / calibrateFace only serves
// the camera feature; drop it too so no dangling face-capture code remains.
const mpBootMarker = '<script>(()=>{var D=f=>{let s=atob(document.getElementById("mp-"+f)'
const mpBootStart = html.indexOf(mpBootMarker)
if (mpBootStart >= 0) {
  const mpBootEnd = html.indexOf('</script>', mpBootStart)
  if (mpBootEnd >= 0) {
    let stop = mpBootEnd + '</script>'.length
    while (html[stop] === '\r' || html[stop] === '\n') stop++
    html = html.slice(0, mpBootStart) + html.slice(stop)
  }
}

// --- make the page transparent before the model finishes loading ---
const extraStyle = [
  '<style data-dsh-ganyu-background>',
  'html,body{background:transparent!important;overflow:hidden!important}',
  '</style>',
  '',
].join('\n')
const headEnd = html.indexOf('</head>')
if (headEnd < 0) throw new Error('no </head>')
html = html.slice(0, headEnd) + extraStyle + html.slice(headEnd)

// Read pointer coordinates in the original camera space, before the original
// head rotation, spring physics, eyelid, iris and cheek updates run.
const pointer = 'o=s?.x||0,l=s?.y||0;mc=Ji(mc,r?1:0,6,e);'
html = patchOnce(html, pointer, pointer +
  'const dshVoice=window.__dshGanyuFrame?.(n,o,l);if(dshVoice)i=dshVoice;')
html = patchOnce(html, 'QE(Z,e),eT(i,u,e);',
  'if(dshVoice?.flush)Qi[2]=0;QE(dshVoice?.face??Z,e),eT(i,dshVoice?.brows??u,e);')

const motion = patchOnce(readFileSync(join(here,'gesture.mjs'),'utf8'),
  'export function makeGestures(', 'function makeGestures(')
const adapter = readFileSync(join(here,'ganyu-speech.js'),'utf8')
if (/<\/script/i.test(motion + adapter)) throw new Error('Invalid inline speech source')
const boot = ['<script data-dsh-ganyu-boot>','(() => {',motion,adapter,'})();','</script>',''].join('\n')

const bodyEnd = html.lastIndexOf('</body>')
if (bodyEnd < 0) throw new Error('no </body>')
return html.slice(0, bodyEnd) + boot + html.slice(bodyEnd)
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  if (!src) throw Error('Pass the original try-on HTML file path as the first argument.')
  const source = readFileSync(src, 'utf8')
  const html = buildGanyuBackground(source)
  writeFileSync(out, html, 'utf8')
  console.log('ganyu background written:', source.length, '->', html.length, 'chars')
}
