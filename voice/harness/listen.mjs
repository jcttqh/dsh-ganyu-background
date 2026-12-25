import {readFileSync,writeFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
const read=(name)=>readFileSync(new URL(name,import.meta.url),'utf8')
const dir=fileURLToPath(new URL('../试听/',import.meta.url))
const poses=JSON.parse(read('sample-frames.json'))
const audio=readFileSync(dir+'04-固定声线.wav')
if(audio.readUInt32LE(24)!==40000||poses.length<160||poses.length>=300)throw Error('unexpected fixture')
const page=read('listen.html').replace('__AUDIO__',audio.toString('base64'))
 .replace('__POINTS__',JSON.stringify(poses))
 .replace('__AVATAR__',()=>JSON.stringify(read('../../background.html')).replaceAll('<','\\u003c'))
writeFileSync(dir+'05-甘雨联动试听.html',page)
console.log('Saved offline sample. Frames '+poses.length)
