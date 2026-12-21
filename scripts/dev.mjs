import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdir, writeFile, rm, access } from 'node:fs/promises';
import path from 'node:path';
import process from 'node:process';
import { setTimeout as delay } from 'node:timers/promises';

const root = process.cwd();
const local = path.join(root, '.local');
await mkdir(local, { recursive: true });
const tokenFile = path.join(local, 'session.token');
const token = randomBytes(32).toString('hex');
await writeFile(tokenFile, token, { mode: 0o600 });
const win = process.platform === 'win32';
const py = await access(path.join(root, win ? '.venv/Scripts/python.exe' : '.venv/bin/python')).then(() => path.join(root, win ? '.venv/Scripts/python.exe' : '.venv/bin/python')).catch(() => win ? 'python' : 'python3');
const npm = win ? 'npm.cmd' : 'npm';
const children = [];
function run(command,args,options={}) {
  const child=spawn(command,args,{cwd:root,stdio:'inherit',env:{...process.env,...options.env},shell:win});
  children.push(child); child.on('exit',(code)=>{if(code && code!==0) shutdown(code)}); return child;
}
function shutdown(code=0) { for(const child of children) if(!child.killed) child.kill(); void rm(tokenFile,{force:true}); process.exit(code); }
process.on('SIGINT',()=>shutdown(0)); process.on('SIGTERM',()=>shutdown(0));
run(py,['-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port','8765','--no-access-log'],{env:{PYTHONPATH:root,SESSION_TOKEN:token,PYTHONUTF8:'1'}});
await delay(1100);
run(npm,['run','dev:web','--','--strictPort']);
for(let tries=0;tries<60;tries++) {
  try { const r=await fetch('http://127.0.0.1:5173'); if(r.ok) break; } catch {}
  await delay(350);
  if(tries===59) { console.error('Vite не запустився. Перевірте node_modules.'); shutdown(1); }
}
run(path.join(root,'node_modules','.bin',win?'electron.cmd':'electron'),['.'],{env:{VITE_DEV_SERVER_URL:'http://localhost:5173'}});
