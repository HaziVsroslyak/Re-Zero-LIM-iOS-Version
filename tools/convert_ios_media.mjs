#!/usr/bin/env node
// Parallel FFmpeg converter for iOS < 18.4 compatibility builds:
// Converts .ogg (Ogg Opus) -> .m4a (AAC) and .webm -> .mp4 (H.264 + AAC).
// Usage:
//   node tools/convert_ios_media.mjs [targetDir] [--jobs=4] [--remove-originals] [--audio-only|--video-only]
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const targetDir = path.resolve(args.find(a => !a.startsWith('--')) || path.join(ROOT, 'public'));
const jobs = Math.max(1, +(args.find(a => a.startsWith('--jobs='))?.split('=')[1] || Math.min(os.cpus().length, 6)));
const removeOriginals = args.includes('--remove-originals');
const audioOnly = args.includes('--audio-only');
const videoOnly = args.includes('--video-only');

function walk(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, e.name);
    if (e.isDirectory()) walk(full, out);
    else out.push(full);
  }
  return out;
}

function runFfmpeg(ffArgs) {
  return new Promise((resolve, reject) => {
    const p = spawn('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-y', ...ffArgs], { stdio: 'inherit' });
    p.on('error', reject);
    p.on('exit', code => (code === 0 ? resolve() : reject(new Error(`ffmpeg exited with code ${code}`))));
  });
}

async function convertFile(src) {
  const ext = path.extname(src).toLowerCase();
  if (ext === '.ogg') {
    const dst = src.slice(0, -4) + '.m4a';
    if (!fs.existsSync(dst)) {
      const tmp = dst + '.tmp.m4a';
      await runFfmpeg(['-i', src, '-vn', '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', tmp]);
      fs.renameSync(tmp, dst);
    }
    if (removeOriginals) fs.unlinkSync(src);
    return 'audio';
  }
  if (ext === '.webm') {
    const dst = src.slice(0, -5) + '.mp4';
    if (!fs.existsSync(dst)) {
      const tmp = dst + '.tmp.mp4';
      await runFfmpeg([
        '-i', src,
        '-c:v', 'libx264', '-profile:v', 'main', '-level', '3.1', '-pix_fmt', 'yuv420p', '-crf', '22',
        '-c:a', 'aac', '-b:a', '128k',
        '-movflags', '+faststart',
        tmp,
      ]);
      fs.renameSync(tmp, dst);
    }
    if (removeOriginals) fs.unlinkSync(src);
    return 'video';
  }
  return null;
}

const files = walk(targetDir).filter(f => {
  const ext = path.extname(f).toLowerCase();
  if (ext === '.ogg' && !videoOnly) return true;
  if (ext === '.webm' && !audioOnly) return true;
  return false;
});

console.log(`Target: ${targetDir}`);
console.log(`Found ${files.length} media files to convert (concurrency=${jobs}, removeOriginals=${removeOriginals})`);

let idx = 0, done = 0, failed = 0;
async function worker() {
  while (idx < files.length) {
    const file = files[idx++];
    try {
      await convertFile(file);
      done++;
      if (done % 250 === 0 || done === files.length) {
        console.log(`Progress: ${done}/${files.length} (failed: ${failed})`);
      }
    } catch (err) {
      failed++;
      console.error(`Failed: ${file} -> ${err.message}`);
    }
  }
}

await Promise.all(Array.from({ length: jobs }, () => worker()));
console.log(`Finished. Converted: ${done}, Failed: ${failed}`);
if (failed > 0) process.exit(1);
