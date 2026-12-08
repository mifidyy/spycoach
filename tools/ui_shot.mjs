// Headless Chrome driver for looking at the SpyCoach app (no Claude-in-Chrome needed).
// usage: node tools/ui_shot.mjs <url> <out.png> [<js> <out2.png>]... [--wait ms] [--size 1600x1000]
//   Each <js> runs in the page (await allowed); the shot is taken after --wait ms (default 2500).
//   Prints the value of each <js> and every console error / exception to stdout.
// example: node tools/ui_shot.mjs 'http://127.0.0.1:8765/#/players' /tmp/a.png \
//            "document.querySelector('#players a').click()" /tmp/b.png
import { spawn } from 'node:child_process';
import { writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); if (i < 0) return d; const v = args[i + 1]; args.splice(i, 2); return v; };
const wait = +opt('--wait', 2500);
const [W, H] = opt('--size', '1600x1000').split('x').map(Number);
const [url, firstShot, ...steps] = args;
if (!url || !firstShot) { console.error('usage: node tools/ui_shot.mjs <url> <out.png> [<js> <out.png>]...'); process.exit(2); }

const port = 9333 + Math.floor(Math.random() * 500);
const prof = mkdtempSync(join(tmpdir(), 'uishot-'));
const chrome = spawn('google-chrome-stable', ['--headless=new', `--remote-debugging-port=${port}`, '--use-angle=swiftshader',
  '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', `--user-data-dir=${prof}`, `--window-size=${W},${H}`, 'about:blank'],
  { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const done = code => { try { chrome.kill('SIGKILL'); } catch {} try { rmSync(prof, { recursive: true, force: true }); } catch {} process.exit(code); };

let target;
for (let i = 0; i < 50 && !target; i++) {
  await sleep(200);
  try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === 'page'); } catch {}
}
if (!target) { console.error('chrome did not start'); done(1); }

const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener('open', r, { once: true }));
let id = 0; const pending = new Map();
ws.addEventListener('message', ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
  if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(m.params.type))
    console.log(`[console.${m.params.type}]`, m.params.args.map(a => a.value ?? a.description).join(' '));
  if (m.method === 'Runtime.exceptionThrown') console.log('[exception]', m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text);
});
const cdp = (method, params = {}) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const shot = async out => {
  await sleep(wait);
  const r = await cdp('Page.captureScreenshot', { format: 'png' });
  writeFileSync(out, Buffer.from(r.result.data, 'base64')); console.log('shot', out);
};

await cdp('Page.enable'); await cdp('Runtime.enable');
await cdp('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
await cdp('Page.navigate', { url });
await shot(firstShot);
for (let i = 0; i + 1 < steps.length; i += 2) {
  const r = await cdp('Runtime.evaluate', { expression: `(async()=>{ return (${steps[i]}); })()`, awaitPromise: true, returnByValue: true });
  const ex = r.result?.exceptionDetails;
  console.log(ex ? `[step ${i / 2 + 1} threw] ${ex.exception?.description ?? ex.text}` : `[step ${i / 2 + 1}] ${JSON.stringify(r.result?.result?.value ?? null)?.slice(0, 500)}`);
  await shot(steps[i + 1]);
}
done(0);
