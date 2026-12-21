import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdir, writeFile, rm, access } from 'node:fs/promises';
import path from 'node:path';
import process from 'node:process';
import { setTimeout as delay } from 'node:timers/promises';
const root=process.cwd(), local=path.join(root,'.local');
await mkdir(local,{recursive:true});
const tokenFile=path.join(local,'session.token');
const token=randomBytes(32).toString('hex');
await writeFile(tokenFile,token,{mode:0o600});
const py=await access(path.join(root,'.venv/bin/python')).then(()=>path.join(root,'.venv/bin/python')).catch(()=> 'python3');
const children=[];
function start(command,args,env={}){const child=spawn(command,args,{cwd:root,stdio:'inherit',env:{...process.env,...env}});children.push(child);child.on('exit',code=>{if(code&&code!==0) stop(code)});return child;}
function stop(code=0){for(const child of children)if(!child.killed)child.kill('SIGTERM');void rm(tokenFile,{force:true});process.exit(code);}
process.on('SIGINT',()=>stop());process.on('SIGTERM',()=>stop());
start(py,['-m','uvicorn','backend.app.main:app','--host','127.0.0.1','--port','8765','--no-access-log'],{PYTHONPATH:root,SESSION_TOKEN:token});
await delay(700);
start('npm',['run','dev:web','--','--strictPort']);
await delay(900);
console.log('Preview stack running: Vite UI :5173, local Python API :8765 (127.0.0.1).');
