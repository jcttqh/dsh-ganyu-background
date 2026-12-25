// Run with Node.js from any directory. Treat the HTML strictly as text.
import { createHash } from 'node:crypto'
import { lstatSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const htmlPath = join(here, '..', 'background.html')
const folder = join(here, '甘雨-五官联动版')
const target = join(folder, '甘雨.vrm')
const size = 16067960
const sha256 = '8246123fc67d9c0c1caf6803fb52b241a82702c119cd96638173e4cecffe7a30'
const matches = data => data.length === size && createHash('sha256').update(data).digest('hex') === sha256

function extract(html) {
  const tag = '<script type="application/octet-stream" id="avatar">'
  const start = html.indexOf(tag)
  const stop = html.indexOf('</script>', start + tag.length)
  if (start < 0 || stop < 0 || html.lastIndexOf(tag) !== start) {
    throw new Error('background.html 中未找到唯一的内嵌甘雨模型。')
  }
  const encoded = html.slice(start + tag.length, stop).replace(/[ \t\r\n]/g, '')
  const model = Buffer.from(encoded, 'base64')
  if (!matches(model) || model.toString('base64') !== encoded) {
    throw new Error('内嵌模型数据损坏或与当前部署版本的 SHA-256 不符。')
  }
  return model
}

function prepare() {
  const existingFolder = lstatSync(folder, { throwIfNoEntry: false })
  if (existingFolder && !existingFolder.isDirectory()) {
    throw new Error('模型目录为链接或不是目录，已停止写入。')
  }
  const existing = lstatSync(target, { throwIfNoEntry: false })
  if (existing) {
    if (!existing.isFile() || existing.size !== size || !matches(readFileSync(target))) {
      throw new Error('已有甘雨.vrm 与部署版本不同或为链接，已保留原文件。')
    }
    console.log('甘雨.vrm 已存在，SHA-256 校验通过。')
    return
  }
  const model = extract(readFileSync(htmlPath, 'utf8'))
  mkdirSync(folder, { recursive: true })
  // Exclusive creation also refuses a file added during extraction.
  writeFileSync(target, model, { flag: 'wx' })
  console.log('已从 background.html 还原甘雨.vrm，SHA-256 校验通过。')
}

try {
  prepare()
} catch (error) {
  console.error(error.message)
  process.exitCode = 1
}
