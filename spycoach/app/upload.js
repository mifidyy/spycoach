// Analyse a demo: drop .dem files anywhere on the page (or use the Library button).
// Each file is uploaded to the local server (demo/data/inbox/), then parsed -> player tracks -> map -> fights and levels -> stabs, swings and his level per enemy.
// The panel at the bottom right shows every step; when the last file is done the viewer opens on the recorder's moments.
const Upload = (() => {
  const queue = []; let busy = false, panel = null, overlay = null, depth = 0;
  const STEP_LABEL = {upload:'uploading', parse:'reading the demo', tracks:'building player tracks', map:'map geometry', fights:'finding fights and levels', moments:'stabs, swings and his level'};
  const ORDER = ['upload','parse','tracks','map','fights','moments'];

  function init(){
    overlay = h('div',{class:'dropov'}, h('div',{}, h('div',{style:'font-size:22px;font-weight:700'},'Drop the demo to analyse it'), h('div',{class:'mute'},'.dem files · several at once is fine')));
    panel = h('div',{class:'uppanel'}); document.body.append(overlay, panel);
    const hasFiles = e => e.dataTransfer && [...(e.dataTransfer.types||[])].includes('Files');
    addEventListener('dragenter', e=>{ if(!hasFiles(e)) return; if(!document.body.classList.contains('archive')){e.preventDefault();return;} e.preventDefault(); depth++; overlay.classList.add('on'); });
    addEventListener('dragover', e=>{ if(!hasFiles(e)) return; if(!document.body.classList.contains('archive')){e.preventDefault();return;} e.preventDefault(); e.dataTransfer.dropEffect='copy'; });
    addEventListener('dragleave', e=>{ if(!hasFiles(e)) return; if(!document.body.classList.contains('archive')){e.preventDefault();return;} depth=Math.max(0,depth-1); if(!depth) overlay.classList.remove('on'); });
    addEventListener('drop', e=>{ if(!hasFiles(e)) return; if(!document.body.classList.contains('archive')){e.preventDefault();return;} e.preventDefault(); depth=0; overlay.classList.remove('on'); add(e.dataTransfer.files); });
  }
  function pick(){ const i=h('input',{type:'file',accept:'.dem',multiple:true,style:'display:none'}); i.onchange=()=>{ add(i.files); i.remove(); }; document.body.append(i); i.click(); }
  function add(files){
    for(const f of files){ const job={name:f.name, file:f, step:'upload', pct:0, state:'queued', el:null};
      if(!/\.dem$/i.test(f.name)){ job.state='error'; job.error='not a .dem file'; }
      queue.push(job); paint(job); }
    run();
  }
  function track(stem, name){ const job={name:name||stem+'.dem', stem, step:'parse', state:'running', el:null}; queue.push(job); paint(job); poll(job); }

  async function run(){ if(busy) return; const job=queue.find(j=>j.state==='queued'); if(!job) return; busy=true; job.state='running'; paint(job);
    try{
      const r = await send(job);
      if(!r.ok){ job.state='error'; job.error=r.error; }
      else { job.stem=r.stem; if(r.exists){ job.state='done'; job.step='done'; job.result=r.result; job.note='already analysed'; } else { job.step='parse'; paint(job); await poll(job); } }
    }catch(e){ job.state='error'; job.error=e.message; }
    paint(job); busy=false;
    if(job.state==='done'){ for(const k of ['corpus','inbox']) delete cache[k];
      if(!queue.some(j=>j.state==='queued'||j.state==='running')) watch(job); }
    run(); }
  // pieces of 32 MB: Cloudflare in front of tf2.top refuses any request over 100 MB (HTTP 413)
  const PIECE = 32<<20;
  function sendPiece(job, uid, i, n){ return new Promise((res,rej)=>{ const x=new XMLHttpRequest(); const f=job.file;
    x.open('POST','/api/uploadpart/'+encodeURIComponent(job.name)+'?id='+uid+'&i='+i+'&n='+n+'&size='+f.size);
    x.upload.onprogress=e=>{ if(e.lengthComputable){ job.pct=(i*PIECE+e.loaded)/f.size; paint(job); } };
    x.onload=()=>{ let r; try{ r=JSON.parse(x.responseText); }catch(e){ return rej(new Error(x.status===413?'the file is too large for the server':'server: '+x.status)); } res(r); };
    x.onerror=()=>rej(new Error('upload failed (connection lost)')); x.send(f.slice(i*PIECE, Math.min(f.size,(i+1)*PIECE))); }); }
  async function send(job){ const n=Math.max(1,Math.ceil(job.file.size/PIECE)); const uid=[...crypto.getRandomValues(new Uint8Array(8))].map(b=>b.toString(16).padStart(2,'0')).join('');
    let r=null; for(let i=0;i<n;i++){ for(let tries=0;;tries++){ try{ r=await sendPiece(job, uid, i, n); break; }catch(e){ if(tries>=2) throw e; await new Promise(z=>setTimeout(z,1500)); } }
      if(!r.ok) return r; } return r; }
  async function poll(job){ for(;;){ await new Promise(r=>setTimeout(r,700)); let s; try{ s=await api('job/'+encodeURIComponent(job.stem),{}); }catch(e){ continue; }
      if(s.state==='running'){ if(s.step) job.step=s.step; paint(job); continue; }
      if(s.state==='done'){ job.state='done'; job.step='done'; job.result=s.result; } else { job.state='error'; job.error=s.error||'analysis stopped'; }
      paint(job); return; } }
  function watch(job){ const r=job.result; if(!r) return; go(Library.url('demo',r.stem)); }

  function paint(job){
    if(!job.el){ job.el=h('div',{class:'upjob'}); panel.append(job.el); }
    const el=job.el; el.innerHTML=''; panel.classList.add('on');
    const close=h('button',{class:'upx',title:'hide',onclick:()=>{ el.remove(); queue.splice(queue.indexOf(job),1); if(!panel.children.length) panel.classList.remove('on'); }},'×');
    el.append(h('div',{class:'row'}, h('b',{class:'grow',style:'overflow:hidden;text-overflow:ellipsis'},job.name), job.state!=='running'?close:''));
    if(job.state==='error'){ el.append(h('div',{style:'color:var(--bad);font-size:12px;margin-top:4px;white-space:normal'},'✕ '+job.error)); return; }
    if(job.state==='queued'){ el.append(h('div',{class:'legend'},'waiting…')); return; }
    if(job.state==='done'){ const r=job.result||{};
      el.append(h('div',{style:'font-size:12px;margin:4px 0;white-space:normal'}, `${job.note?job.note+' · ':''}${r.map||''} · ${r.minutes} min · ${r.players} players`+(r.recorder?` · recorded by ${r.recorder} (${r.cls})${r.stabs!=null?', '+r.stabs+' backstabs':''}`:' · no recorder found')),
        h('div',{class:'row'}, h('button',{class:'pri',onclick:()=>watch(job)},'Open demo'))); return; }
    const k=ORDER.indexOf(job.step); const frac = job.step==='upload' ? 0.25*(job.pct||0) : 0.25+0.75*Math.max(0,k-1)/(ORDER.length-1);
    el.append(h('div',{class:'bar',style:'margin:6px 0'},h('i',{style:`width:${Math.round(100*frac)}%`})),
      h('div',{class:'upsteps'}, ORDER.map((s,i)=>h('span',{class:i<k?'ok':i===k?'now':''}, (i<k?'✓ ':i===k?'● ':'')+STEP_LABEL[s]+(s==='upload'&&i===k&&job.pct?` ${Math.round(100*job.pct)}%`:'')))));
  }
  document.readyState==='loading' ? addEventListener('DOMContentLoaded', init) : init();
  return {add, pick, track};
})();
