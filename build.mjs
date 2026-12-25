// Embed background.html into client.js.
// Usage: node build.mjs   (or run it with the DSH Electron node runtime)
import { readFileSync, writeFileSync, renameSync } from 'node:fs'
import { Script } from 'node:vm'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const template = readFileSync(join(here, 'client.template.js'), 'utf8')
const html = readFileSync(join(here, 'background.html'), 'utf8')
const marker = '__BACKGROUND_HTML__'
if (!template.includes(marker)) throw new Error('client.template.js is missing the ' + marker + ' marker')
// A replacer function keeps `$&`, `$'`, `$$` in the artwork's HTML/JS literal.
let client=template
for (const name of ['events','stream']) {
  const key='__GANYU_'+name.toUpperCase()+'__'
  if(!client.includes(key))throw Error('Missing '+key)
  const code=readFileSync(join(here,name+'.js'),'utf8').trim().replace(/\r?\n(?=.)/g,'\n    ')
  client=client.replace(key,()=>code)
}
client=client.replace(marker,()=>JSON.stringify(html))
new Script(client)
const temp=join(here,'client.js.'+process.pid+'.tmp')
writeFileSync(temp,client,'utf8')
renameSync(temp,join(here,'client.js'))
console.log('client.js written; background.html embedded (' + Buffer.byteLength(html, 'utf8') + ' bytes)')
