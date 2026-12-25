// Embed background.html into client.js.
// Usage: node build.mjs   (or run it with the DSH Electron node runtime)
import { readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const template = readFileSync(join(here, 'client.template.js'), 'utf8')
const html = readFileSync(join(here, 'background.html'), 'utf8')
const marker = '__BACKGROUND_HTML__'
if (!template.includes(marker)) throw new Error('client.template.js is missing the ' + marker + ' marker')
// A replacer function keeps `$&`, `$'`, `$$` in the artwork's HTML/JS literal.
writeFileSync(join(here, 'client.js'), template.replace(marker, () => JSON.stringify(html)), 'utf8')
console.log('client.js written; background.html embedded (' + Buffer.byteLength(html, 'utf8') + ' bytes)')
