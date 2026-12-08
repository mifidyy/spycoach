// Demo viewer. Left: the moments of the player you watch (stabs, swings, deaths, fights) — click one to replay it.
// Middle: the map (2D) or the 3D view. Both draw the SAME coach overlay (coach() below): his level for this demo as a badge over his head,
//   a short arrow at his side for the way he is strafing (longer = longer strafe), and ONE dotted line: where you go for the stab of his level.
// Right: his level in this demo and why (every encounter that went into it, click to jump).
const Viewer = (() => {
  let V = null;
  const overlays = [];
  const OPT_COL = {inside:'#0ea5b7', circle:'#2f6fe0', matador:'#7b8496', glue:'#1d8a5a'};
  const OPT_NAME = {inside:'inside stab', circle:'circle strafe', matador:'matador', glue:'glue stab'};

  // ------------------------------------------------------------------ load
  function leave(){
    if(V?.playing) pause();
    if(V?.mode3d&&window.Viewer3D) Viewer3D.setActive(V,false);
  }
  async function render(root, parts, q){
    const stem = parts[0];
    if(!stem){ root.replaceChildren(h('div',{class:'library-page'},h('h1',{},'Replay'),h('a',{href:'#/library'},'Choose a demo in the Library'))); return; }
    if(V&&V.stem===stem&&root.querySelector('.vwrap')){ if(V.mode3d&&window.Viewer3D) Viewer3D.setActive(V,true,V.wrap3d); applyQuery(q); return; }
    const hash = location.hash;
    root.innerHTML='<div style="padding:20px">loading demo…</div>';
    const meta = await api('demo/'+encodeURIComponent(stem));
    const buf = await (await fetch('/api/demo/'+encodeURIComponent(stem)+'/tracks')).arrayBuffer();
    const mp = await api('map/'+meta.map).catch(()=>null);
    if(hash!==location.hash) return;
    if (V && V.mode3d && window.Viewer3D) Viewer3D.setActive(V,false);
    V?.observer?.disconnect();
    V = build(stem, meta, buf, mp);
    layout(root);
    applyQuery(q);
  }

  function build(stem, meta, buf, mp){
    const dv = new DataView(buf); const hl = dv.getUint32(0,true);
    const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf,4,hl)));
    let off = 4+hl; const T = {};
    for (const [k,dt] of head.fields){ const n = head.n*head.m; const C = dt==='int16'?Int16Array:Int8Array; T[k] = new C(buf.slice(off, off+n*C.BYTES_PER_ELEMENT)); off += n*C.BYTES_PER_ELEMENT; }
    const S = {stem, meta, T, n:head.n, m:head.m, map:mp, t:0, playing:false, speed:1, a:meta.rec!=null?meta.rec:0, b:null, bPinned:false, follow:true, pair:null,
      moments:[], mfilter:new Set(['normal','trick','stabbed','fight']), mi:-1, opt:null, sim:null, stopAt:null, intent:null,
      sx:1, cx:0, cy:0, last:performance.now(), drag:null, show:{names:true, nearby:false, arrows:true, coach:false, options:false}, dlv:{}, mode3d:false, bs:meta.block_s};
    let x0=1e9,x1=-1e9,y0=1e9,y1=-1e9;
    for (let i=0;i<T.x.length;i+=7){ const x=T.x[i], y=T.y[i]; if (x===-32768) continue; if(x<x0)x0=x; if(x>x1)x1=x; if(y<y0)y0=y; if(y>y1)y1=y; }
    S.bounds=[x0-300,y0-300,x1+300,y1+300];
    return S;
  }
  const X=(c,i,k)=>{ const v=V.T[k][i*V.m+c]; return v===-32768?NaN:v; };
  const I8=(c,i,k)=>{ const v=V.T[k][i*V.m+c]; return v===-128?NaN:v; };
  // player state from the parser (demo/pstate.py): bits 1 knife, 2 other melee, 4 gun, 8 cloaked, 16 disguised, 32 Dead Ringer fake death, 64 hand raised; null = unknown
  const STB=(c,i)=>{ if(!V.T.st) return null; const v=V.T.st[Math.max(0,Math.min(V.n-1,Math.round(i)))*V.m+c]; return v===-128?null:v; };
  const CHG=(c,i)=>{ if(!V.T.chg) return 0; const v=V.T.chg[Math.max(0,Math.min(V.n-1,Math.round(i)))*V.m+c]; return v===-128?0:v; };
  const CM=(c,i)=>{ if(!V.T.cm) return 0; const v=V.T.cm[Math.max(0,Math.min(V.n-1,Math.round(i)))*V.m+c]; return v===-128?0:v; };
  const DCLS=(c,i)=>{ if(!V.T.dcls) return 0; const v=V.T.dcls[Math.max(0,Math.min(V.n-1,Math.round(i)))*V.m+c]; return v===-128?0:v; };
  function stateText(c,i){ const s=STB(c,i); if(s==null) return null; const o=[];
    o.push(s&1?'knife out':s&2?'melee out':s&4?'gun / other out':'weapon unknown');
    if(s&32) o.push('Dead Ringer: fake death'); else if(s&8) o.push('cloaked');
    if(s&16){ const dc=DCLS(c,i); o.push('disguised'+(CLS[dc]?' as '+CLS[dc]:'')); }
    if(s&64) o.push('hand raised (backstab possible)');
    const cg=CHG(c,i); if(cg&2) o.push('CHARGING (shield): he goes straight, can barely turn — step aside'); else if(cg&1){ const cm=CM(c,i); o.push('shield'+(cm>=100?', charge ready':cm>0?`, charge ${cm} %`:'')); }
    return o.join(' · '); }
  function pos(c, tf){ if(c==null||c<0) return null; const i=Math.max(0,Math.min(V.n-1,Math.floor(tf))), w=tf-i, i2=Math.min(i+1,V.n-1);
    const x0=X(c,i,'x'), y0=X(c,i,'y'), z0=X(c,i,'z'); if (isNaN(x0)) return null;
    const x1=X(c,i2,'x'), y1=X(c,i2,'y'), z1=X(c,i2,'z'); const ya=X(c,i,'yaw')/50, yb=X(c,i2,'yaw')/50;
    let xx=x0,yy=y0,zz=z0,yaw=ya; if (w>0&&!isNaN(x1)&&Math.hypot(x1-x0,y1-y0)<400){ xx=x0+(x1-x0)*w; yy=y0+(y1-y0)*w; zz=z0+(z1-z0)*w; const d=((yb-ya+540)%360)-180; yaw=ya+d*w; }
    const p=X(c,i,'pitch'); return {x:xx,y:yy,z:zz,yaw, pitch:isNaN(p)?0:p/100, hp:X(c,i,'hp'), cls:I8(c,i,'cls')}; }
  // the recorded path of a player from tf for k blocks (stops at death / teleport) — the arrows in 2D and 3D both use this
  function path(c, tf, k, back){ const out=[]; if(c==null) return out; const s=back?-1:1; let prev=null, miss=0;
    for(let j=0;j<=k;j++){ const p=pos(c, Math.max(0,Math.min(V.n-1, tf+s*j))); if(!p){ if(++miss>5||j===0) break; continue; } if(prev&&Math.hypot(p.x-prev.x,p.y-prev.y)>120*(miss+1)) break; miss=0; out.push(p); prev=p; } return out; }
  function reviewArrow(){
    const active=(V.reviewCues||[]).filter(c=>c.start<=V.t&&V.t<=c.end);
    const cue=active.find(c=>c.id===V.selectedCue)||active.reduce((best,c)=>!best||Math.abs(c.at-V.t)<Math.abs(best.at-V.t)?c:best,null);
    if(!cue)return null;
    const start=Math.max(cue.start,Math.round(V.t-.22/V.bs));
    const pts=path(V.b,start,Math.min(cue.end,Math.round(V.t+.35/V.bs))-start);
    if(pts.length<2)return null;
    return {pts,label:cue.label,color:roleColor(V.b,V.b,V.a,V.meta.cols[V.b].team)};
  }
  // level 3: his two points = where his sideways direction (across the line to `other`) flipped in the last 3 s; null if fewer than 2 flips
  function twoPoints(c, other, tf){ if(c==null||other==null) return null; const P=[]; for(let j=50;j>=0;j--){ const p=pos(c,tf-j), q=pos(other,tf-j); P.push(p&&q?[p,q]:null); }
    const lat=[]; for(let k=1;k<P.length;k++){ const A0=P[k-1], A1=P[k]; if(!A0||!A1){ lat.push(0); continue; } const [p,q]=A1; const ux=q.x-p.x, uy=q.y-p.y, L=Math.hypot(ux,uy)||1; const vx=(A1[0].x-A0[0].x)/V.bs, vy=(A1[0].y-A0[0].y)/V.bs; lat.push((-uy*vx+ux*vy)/L); }
    const ends={1:[],'-1':[]}; let prev=0, run=0, cur=0;
    for(let k=0;k<lat.length;k++){ const sg=Math.abs(lat[k])>90?Math.sign(lat[k]):0; if(sg===0) continue; if(sg===cur) run++; else { cur=sg; run=1; } if(run===2&&prev&&cur!==prev){ const p=P[k+1-2]&&P[k+1-2][0]; if(p) ends[prev].push(p); } if(run===2) prev=cur; }
    if(!ends[1].length||!ends['-1'].length) return null; const m=a=>({x:a.reduce((s,p)=>s+p.x,0)/a.length, y:a.reduce((s,p)=>s+p.y,0)/a.length, z:a.reduce((s,p)=>s+p.z,0)/a.length});
    return [m(ends[1]), m(ends['-1'])]; }
  function showPoints(){ if(V.b==null) return null; const mv=moveOf(V.b); const L=V.levels&&V.levels.players.find(p=>p.col===V.b); if(!((mv&&(mv.code==='3'||mv.code==='3j'))||(L&&L.stab==='3'))) return null; return twoPoints(V.b, V.a, V.t); }
  function simAt(tf){ const g=V.sim; if(!g) return null; const k=Math.max(0,Math.min(g.path.length-1,tf-g.s0)); const k0=Math.floor(k), w=k-k0, q0=g.path[k0], q1=g.path[Math.min(g.path.length-1,k0+1)]; const r=pos(V.a,g.s0)||{}; return {...r, x:q0[0]+(q1[0]-q0[0])*w, y:q0[1]+(q1[1]-q0[1])*w, yaw:q0[2]}; }
  function me(tf){ return simAt(tf) || pos(V.a,tf); }
  function moveOf(col){ const I=V.intent; if(!I||col==null) return null; const who = col===V.a?'a':col===V.b?'b':null; if(!who) return null;
    const si=Math.min(I[who].length-1, Math.max(0,Math.floor(Math.round(V.t)/I.stride))); const code=I.names[I[who][si]]; if(!code||code==='mixed') return null; return {code, eng:!!I[who+'_eng'][si]}; }


  // ------------------------------------------------------------------ coach overlay: computed ONCE here, drawn by 2D (below) and 3D (viewer3d.js)
  // his level for the overlay: the clicked moment's own reading while you watch that moment, else his level in this demo, else his overall level (other demos)
  function profileLevel(c){
    const local=V.dlv?.[c], known=local?.confirmed?.[pos(c,V.t)?.cls ?? V.meta.cols[c].cls];
    return known ? {...local,level:known,sure:true,confirmedProfile:true,why:local.why||[]} : local?.level ? local : null;
  }
  const dlevel = c => { if(!V||c==null) return null; const m=V.moments[V.mi], profile=profileLevel(c);
    if(V.lvOverride&&c===V.b) return {level:V.lvOverride, sure:true, n:1, why:[], moment:true};             // Swipe page: the badge shows the reading being rated
    if(profile?.confirmedProfile) return profile;
    if(m&&c===V.b&&m.vs===c&&V.t>=m.b-40&&V.t<=(m.e||m.b)+12){ const l=m.kind==='fight'?(m.tags||[])[0]:m.lvl; if(l&&LV[l]&&!['still','mixed'].includes(l)){ const D=V.dlv&&V.dlv[c]; if(!D||lvFam(D.level)!==lvFam(l)) return {level:l, sure:true, n:1, why:[], moment:true}; } }   // only a different level family overrides (1 vs 1 inside stays his demo level)
    return profile; };
  // his sideways movement as seen from `ref` (you): dir +1 = to your LEFT, -1 = to your right, 0 = not strafing sideways.
  // secs = how long THIS strafe lasts (the whole run in one direction, from the recording): a juke is short, a long strafe is long.
  // p0 / p1 = where this strafe started / where it ends (for a level 3 these are his two spots). v = his velocity now (u/s).
  function strafe(col, ref, tf){
    const lat=i=>{ const p=pos(col,i), q=pos(col,i+1), r=pos(ref,i); if(!p||!q||!r) return null; const ux=p.x-r.x, uy=p.y-r.y, L=Math.hypot(ux,uy)||1; const vx=(q.x-p.x)/V.bs, vy=(q.y-p.y)/V.bs; if(Math.hypot(vx,vy)>1500) return null; return {l:(-vx*uy+vy*ux)/L, vx, vy}; };
    const sg=x=>x>60?1:x<-60?-1:0; const i0=Math.round(tf); const c0=lat(i0); if(!c0) return null;
    const v={x:c0.vx, y:c0.vy}; const dir=sg(c0.l); if(!dir) return {dir:0, secs:0, v};
    const walk=st=>{ let i=i0, gap=0, last=i0; for(let k=0;k<60;k++){ const c=lat(i+st); if(!c) break; const s=sg(c.l); if(s===-dir) break; i+=st; if(s===0){ if(++gap>2) break; } else { gap=0; last=i; } } return last; };
    const a=walk(-1), b=walk(1); return {dir, secs:(b-a+1)*V.bs, v, p0:pos(col,a), p1:pos(col,b+1)}; }
  // TODO 8: the matador has to START before he arrives. Causal (last 0.3 s only): he closes in fast and does not strafe sideways -> 'matador: start now', ~1 s before contact,
  // whether his level is known or not ('looks like 0/2 now' when it is not). null when it does not apply.
  function matadorCue(col, ref, tf){ const i=Math.round(tf), k=5; const p0=pos(col,i-k), p1=pos(col,i), r0=pos(ref,i-k), r1=pos(ref,i); if(!p0||!p1||!r0||!r1) return null;
    const d0=Math.hypot(p0.x-r0.x,p0.y-r0.y), d1=Math.hypot(p1.x-r1.x,p1.y-r1.y); const vr=(d0-d1)/(k*V.bs);                          // closing speed (u/s), + = coming together
    if(d1<70||d1>450||vr<140) return null; const eta=d1/vr; if(eta>1.1) return null;
    const ux=(p1.x-r1.x)/d1, uy=(p1.y-r1.y)/d1, vx=(p1.x-p0.x)/(k*V.bs), vy=(p1.y-p0.y)/(k*V.bs); const side=Math.abs(-vx*uy+vy*ux);          // his sideways speed as seen from you
    const L=dlevel(col); const fam=L?lvFam(L.level):null;
    if(fam==='0') return {eta, sure:!!L.sure, why:L.sure?'level 0/2':'level 0/2 (unsure)'};
    if(fam==null&&side<90) return {eta, sure:false, why:'looks like 0/2 now (no sideways strafe)'};
    return null; }
  function coachInput(block, authored=false){
    const weaponAt=t=>{
      const bits=STB(V.a,t);
      return bits==null?null:bits&1?'knife':bits&6?'other':null;
    };
    const nearbyAt=t=>V.meta.cols.flatMap((_,i)=>{
      if(i===V.a||i===V.b) return [];
      const p=pos(i,t);
      return p&&!(STB(i,t)&40)?[p]:[];
    });
    return {pos,a:V.a,b:V.b,block,step:V.bs,map:V.map,authored,actors:nearbyAt,weapon:weaponAt};
  }

  function activeCoaching(){
    const lesson=V.coaching;
    return !EMBED&&lesson&&lesson.a===V.a&&lesson.b===V.b?lesson:null;
  }

  function coachingArrow(){
    const lesson=activeCoaching();
    if(!lesson?.plan?.cue||Math.abs(V.t-lesson.plan.block)>.6||V.playing) return null;
    return {pts:lesson.plan.cue,label:'Observed movement',color:roleColor(V.b,V.b,V.a,V.meta.cols[V.b].team)};
  }

  function recordedCoachingTrace(){
    const lesson=activeCoaching(), example=lesson?.example;
    if(!example||V.t<=example.decision) return [];
    const frames=Math.min(Math.floor(V.t),example.result)-example.decision;
    return [V.a,V.b].map(col=>({pts:path(col,example.decision,frames),color:roleColor(col,V.b,V.a,V.meta.cols[col].team)}))
      .filter(track=>track.pts.length>=2);
  }

  function counterPath(){
    const lesson=activeCoaching(), plan=lesson?.plan;
    if(!plan?.route||Math.abs(V.t-plan.block)>.6||V.playing) return null;
    return {pts:plan.route,col:plan.move==='disengage'?'#0e7490':'#2457d6',label:plan.title,sharp:true,z:pos(V.a,plan.block)?.z};
  }

  function coachingPanel(){
    const lesson=activeCoaching(), plan=lesson?.plan, example=lesson?.example;
    const analyse=h('button',{type:'button',onclick:()=>{
      pause();
      const input=coachInput(Math.round(V.t));
      const proposed=Coach.findCue(input);
      V.coaching={a:V.a,b:V.b,plan:proposed};
      V.show.coach=true;
      if(proposed) setT(proposed.block);
      else paintInfo();
    }},'Find a cue at this point');
    const showStage=()=>V.canvas.closest('.vstage')?.scrollIntoView({block:'nearest'});
    const playback=example?h('button',{type:'button',onclick:()=>{
      if(V.playing) pause();
      V.t=example.decision;
      V.stopAt=Math.min(V.n-1,example.result+8);
      showStage();
      toggle();
    }},'Play the recorded outcome'):null;
    const outcome=example&&V.t>=example.result&&V.meta.events.find(e=>e.t==='death'&&e.b===example.result&&
      ((e.a===V.a&&e.v===V.b)||(e.a===V.b&&e.v===V.a)));
    const miss=outcome&&!outcome.stab&&(V.meta.swings||[]).find(s=>s.res==='miss'&&s.tgt===V.b&&s.b>=example.decision&&s.b<example.result);
    const aRecorded=V.meta.cols[V.a].name;
    const bRecorded=V.meta.cols[V.b].name;
    return h('details',{class:'card coaching',open:V.show.coach,ontoggle:e=>{
      if(!e.currentTarget.isConnected) return;
      V.show.coach=e.currentTarget.open;
      draw();
    }},h('summary',{},'How could I play this?'),
      plan?h('div',{class:'coach-steps'},
        h('h3',{},plan.title),h('p',{class:'legend'},tm(plan.block*V.bs)+' · '+plan.origin),
        h('p',{},h('b',{},'Cue '),plan.observed),
        h('p',{},h('b',{},'Move '),plan.action),
        h('p',{},h('b',{},'Exit '),plan.exit),
        h('div',{class:'row scope-actions'},h('button',{type:'button',onclick:()=>{pause();setT(plan.block);showStage();}},'Jump to cue'),playback),
        outcome?h('p',{role:'status'},'Recorded outcome · ',outcome.stab?
          (outcome.a===V.a?aRecorded+' backstabbed '+bRecorded:bRecorded+' backstabbed '+aRecorded):
          (outcome.a===V.a?aRecorded+' killed '+bRecorded:bRecorded+' killed '+aRecorded),miss?' after '+aRecorded+' missed a knife swing.':null):null,
        !example?analyse:null):
      h('div',{},lesson?h('p',{class:'mute'},'This window has no clear cue for a supported manoeuvre. Keep watching for a change of angle or spacing.'):
        h('p',{class:'mute'},'Pause where you would make a decision. Coaching uses the movement and space visible through that frame.'),
        analyse),
      example?h('p',{},Coach.examples.filter(item=>item!==example).map(item=>h('a',{href:Coach.exampleURL(item,V.context?.get('from'))},item.title))):null);
  }

  function layout(root){
    root.innerHTML=''; root.classList.add('on');
    const side = h('div',{class:'vside'});
    const canvas = h('canvas',{id:'vcanvas'});
    const wrap3d = h('div',{id:'v3d',style:'position:absolute;inset:0;display:none;background:#dfe4ec'});
    const hud = h('div',{class:'vhud',id:'vhud'});
    const tools = h('div',{class:'vtools'},
      h('div',{class:'seg'}, h('button',{id:'m2d',class:'on',onclick:()=>setMode3d(false)},'2D'), h('button',{id:'m3d',onclick:()=>setMode3d(true)},'3D')),
      tbtn('arrows','Movement cues'), tbtn('names','Participants'), tbtn('nearby','Nearby players'),
      viewColorTools(()=>draw()),
      h('button',{id:'bfollow',class:'on',title:'keep both of you in view',onclick:()=>{ V.follow=!V.follow; $('#bfollow').classList.toggle('on',V.follow); draw(); }},'follow'));
    const key = h('div',{class:'vkey',id:'vkey'},   // what the overlay means (always visible, small)
      h('div',{},h('span',{class:'kb'},'Level'),' his level (over his head)'),
      h('div',{},h('span',{class:'ka'}),' the way he strafes right now, seen from the watched player (longer = longer strafe)'),

      h('div',{},h('span',{class:'kr'}),' his back: a backstab works from here'));
    fastBadge=h('div',{class:'vfast'},'2×');
    const stage = h('div',{class:'vstage'}, canvas, wrap3d, hud, fastBadge, tools, key);
    const tl = h('canvas',{id:'tl'});
    const scrub=EMBED?null:h('input',{class:'demo-scrub',type:'range',min:0,max:V.n-1,value:0,'aria-label':'Position in the demo',oninput:e=>{V.stopAt=null;V.sim=null;setT(+e.target.value);}});
    const bar = h('div',{class:'vbar'}, h('div',{class:'row'},
      h('button',{title:'previous moment  [',onclick:()=>stepMoment(-1)},'⏮'), h('button',{id:'play','aria-label':'Play or pause',class:'pri',onclick:()=>toggle()},'▶'), h('button',{title:'next moment  ]',onclick:()=>stepMoment(1)},'⏭'),
      h('select',{id:'spd','aria-label':'Playback speed',onchange:e=>V.speed=+e.target.value}, [0.25,0.5,1,2,4].map(s=>h('option',{value:s,selected:s===1},s+'×'))),
      h('span',{id:'tt',class:'mono'}), h('span',{class:'legend grow',id:'tlhint'},'space play · ← → step · [ ] previous / next moment · drag the map, wheel to zoom'),
      h('span',{class:'mono mute'},V.meta.map)), scrub, tl);
    if(EMBED) bar.append(buildPlayer());
    const main = h('div',{class:'vmain'}, stage, bar);
    const heading = EMBED?null:h('div',{class:'replay-heading'});
    const info = h('div',{class:'vinfo'});
    if(heading) root.append(heading);
    root.append(h('div',{class:'vwrap'}, side, main, info));
    Object.assign(V,{canvas, tl, scrub, side, info, wrap3d, hud, heading});
    V.observer=new ResizeObserver(()=>{if(V?.canvas===canvas&&root.classList.contains('on')){sizeCanvas();draw();}});
    V.observer.observe(stage);
    canvas.addEventListener('wheel',e=>{e.preventDefault();const r=canvas.getBoundingClientRect();const mx=e.clientX-r.left,my=e.clientY-r.top;const wx=sx2w(mx),wy=sy2w(my);const f=Math.exp(-e.deltaY*0.0015);V.sx=Math.max(0.02,Math.min(8,V.sx*f));V.cx=wx-(mx-canvas.clientWidth/2)/V.sx;V.cy=wy+(my-canvas.clientHeight/2)/V.sx;V.zoomed=true;draw();},{passive:false});
    canvas.addEventListener('mousedown',e=>{V.drag={x:e.clientX,y:e.clientY,cx:V.cx,cy:V.cy,moved:false};canvas.style.cursor='grabbing';});
    addEventListener('mouseup',e=>{ if(V&&V.drag){ if(!V.drag.moved&&e.target===canvas) clickCanvas(e); V.drag=null; canvas.style.cursor='grab'; } });
    addEventListener('mousemove',e=>{ if(V&&V.drag){ const dx=e.clientX-V.drag.x, dy=e.clientY-V.drag.y; if(Math.abs(dx)+Math.abs(dy)>3){ V.drag.moved=true; if(V.follow){ V.follow=false; $('#bfollow').classList.remove('on'); } } V.cx=V.drag.cx-dx/V.sx; V.cy=V.drag.cy+dy/V.sx; draw(); } });
    tl.addEventListener('mousedown',e=>{ const sc=ev=>{const r=tl.getBoundingClientRect();V.sim=null;V.stopAt=null;setT((ev.clientX-r.left)/r.width*(V.n-1));}; sc(e); const mv=ev=>sc(ev); const up=()=>{removeEventListener('mousemove',mv);removeEventListener('mouseup',up);}; addEventListener('mousemove',mv); addEventListener('mouseup',up); });
    tl.addEventListener('mousemove',e=>{ const r=tl.getBoundingClientRect(); const b=(e.clientX-r.left)/r.width*(V.n-1); const m=nearestMoment(b, 6/r.width*(V.n-1)); tl.title=m?tm(m.b*V.bs)+'  '+momentText(m):''; });
    if(!window._vkeys){ window._vkeys=true; addEventListener('keydown',keyHandler); addEventListener('keyup',keyUp); }
    sizeCanvas(); paintSide(); paintInfo();
  }
  // who is who: highlight on/off + the two colours (saved in this browser; the 3D view and Swipe use the same ones)
  function viewColorTools(redraw){ const p=viewPrefs();
    const pick=(key,title)=>{ const i=h('input',{type:'color',value:p[key],title,class:'vcolor',oninput:e=>{ setViewPref({[key]:e.target.value}); redraw(); }}); return i; };
    const on=h('button',{class:p.highlight?'on':'',title:'colour the player you recognize and the one he fights, instead of the team colours',onclick:e=>{ const v=!viewPrefs().highlight; setViewPref({highlight:v}); e.target.classList.toggle('on',v); redraw(); }},'who is who');
    return h('span',{class:'vcolors'},on,pick('subject','colour of the player you recognize'),pick('opponent','colour of the player he fights')); }
  addEventListener('storage',e=>{ if(e.key===VIEW_KEY&&V){ draw(); } });
  function tbtn(key,label,title){ return h('button',{class:V.show[key]?'on':'',title:title||'',onclick:e=>{ V.show[key]=!V.show[key]; e.target.classList.toggle('on',V.show[key]); if(key==='options'){ V.opt=null; loadOptions(); } draw(); }},label); }
  const EMBED = new URLSearchParams(location.search).get('embed')==='1';           // inside the Swipe page: no side panels; answer keys go to the page around it
  if(EMBED){ document.documentElement.classList.add('embed'); addEventListener('keydown',e=>{ if(['INPUT','SELECT','TEXTAREA'].includes(e.target.tagName)) return; if(e.code!=='Space'){ try{ parent.postMessage({swipeKey:e.key},location.origin); }catch(_){} } }); }
  if(EMBED)addEventListener('message',e=>{
    const m=e.data;
    if(e.origin!==location.origin||e.source!==parent||!V?.clip||m?.replayHash!==V.replayHash||!Array.isArray(m.reviewCues))return;
    V.reviewCues=m.reviewCues;V.selectedCue=m.selectedCue;V.cueRevision=(V.cueRevision||0)+1;
    if(Number.isFinite(m.seek)){
      pause();
      playerEl?._jump(m.seek);
    }else draw();
  });
  // ---- playback keys (viewer and Swipe clip). Hold W = 2x, hold S = 0.5x, hold Space = 2x (tap Space = play / pause): while held it plays, also when it was paused, and pauses again on release.
  // Hold A / D = scrub back / forward in very small steps (a few per second per block), tap = one frame; playback is paused while you hold and resumes after if it was playing.
  const SPEEDS=[0.25,0.5,1,2,4];
  let fastBadge=null, heldSrc=null, heldSpeed=null, heldWasPaused=false, spaceTimer=null, flashTimer=null;
  let scrubKey=null, scrubTimer=null, scrubWasPlaying=false;
  const typing=e=>{ const t=e.target; return !!t&&(t.tagName==='TEXTAREA'||t.tagName==='SELECT'||(t.tagName==='INPUT'&&!['range','checkbox','button'].includes(t.type))); };
  function showBadge(text,keep){ if(!fastBadge) return; fastBadge.textContent=text; fastBadge.style.display='block'; clearTimeout(flashTimer); if(!keep) flashTimer=setTimeout(()=>{ if(heldSrc==null) fastBadge.style.display='none'; },900); }
  function holdStart(src,factor,playIfPaused){ if(!V||heldSrc!=null) return; heldSrc=src; heldSpeed=V.speed; V.speed=heldSpeed*factor; heldWasPaused=!V.playing;
    if(playIfPaused&&heldWasPaused) toggle(); showBadge((heldSpeed*factor)+'×',true); }
  function holdEnd(src){ if(heldSrc==null||(src&&heldSrc!==src)) return; if(V){ V.speed=heldSpeed; if(heldWasPaused&&V.playing) toggle(); }
    heldSrc=null; heldSpeed=null; heldWasPaused=false; if(fastBadge) fastBadge.style.display='none'; }
  function nudge(blocks){ if(!V) return; if(EMBED&&playerEl&&V.clip) playerEl._jump(Math.round(V.t)+blocks); else { V.sim=null; setT(Math.round(V.t)+blocks); } }
  function scrubStart(code,dir,big){ if(scrubKey) return; scrubKey=code; scrubWasPlaying=!!V.playing; if(V.playing) toggle(); nudge(dir);
    scrubTimer=setTimeout(()=>{ scrubTimer=setInterval(()=>nudge(dir*(big?5:1)),45); },260); }
  function scrubEnd(code){ if(scrubKey!==code) return; clearTimeout(scrubTimer); clearInterval(scrubTimer); scrubTimer=null; scrubKey=null; if(scrubWasPlaying&&V&&!V.playing) toggle(); scrubWasPlaying=false; }
  function keyHandler(e){ if(!V||!$('#viewer').classList.contains('on')||typing(e)||e.ctrlKey||e.metaKey||e.altKey) return;
    const k=e.code;
    if(k==='Space'){ e.preventDefault(); if(e.repeat||spaceTimer||heldSrc==='Space') return; spaceTimer=setTimeout(()=>{ spaceTimer=null; holdStart('Space',2,true); },250); return; }
    if(k==='KeyW'||k==='KeyS'){ e.preventDefault(); if(!e.repeat) holdStart(k,k==='KeyW'?2:0.5,true); return; }
    if(k==='KeyA'||k==='KeyD'){ e.preventDefault(); if(!e.repeat) scrubStart(k,k==='KeyD'?1:-1,e.shiftKey); return; }
    if(EMBED&&playerEl&&V.clip){ const sh=e.shiftKey;
      if(k==='ArrowRight'||k==='ArrowLeft'){ e.preventDefault(); const d=k==='ArrowRight'?1:-1; if(sh) playerEl._step(d); else playerEl._rel(5*d); return; }
      if(k==='Period'||k==='Comma'){ playerEl._step(k==='Period'?1:-1); return; }
      if(k==='Home'){ playerEl._jump(V.clip[0]); return; } }
    if(EMBED) return;
    if(e.key==='['){stepMoment(-1);} else if(e.key===']'){stepMoment(1);} else if(k==='ArrowRight'){V.sim=null;setT(V.t+(e.shiftKey?17:1));} else if(k==='ArrowLeft'){V.sim=null;setT(V.t-(e.shiftKey?17:1));} }
  function keyUp(e){ if(!V) return; const k=e.code; if(k==='Space'&&!typing(e)) e.preventDefault();          // a focused button must not also click on Space
    if(k==='Space'){ if(spaceTimer){ clearTimeout(spaceTimer); spaceTimer=null; if($('#viewer').classList.contains('on')&&!typing(e)) toggle(); } else holdEnd('Space'); }
    else if(k==='KeyW'||k==='KeyS') holdEnd(k);
    else if(k==='KeyA'||k==='KeyD') scrubEnd(k); }
  addEventListener('blur',()=>{ clearTimeout(spaceTimer); spaceTimer=null; holdEnd(); if(scrubKey) scrubEnd(scrubKey); });          // alt-tab while holding: let go
  function sizeCanvas(){ if(!V) return; const d=devicePixelRatio||1; for(const c of [V.canvas,V.tl]){ c.width=c.clientWidth*d; c.height=c.clientHeight*d; } }
  const sx2w=mx=>V.cx+(mx-V.canvas.clientWidth/2)/V.sx, sy2w=my=>V.cy-(my-V.canvas.clientHeight/2)/V.sx;
  function frame(){ // camera: keep A and B in view (or A alone), smoothly
    const pa=pos(V.a,V.t), pb=pos(V.b,V.t), target=pa||pb;
    if(!target) return;
    const W=V.canvas.clientWidth||800, H=V.canvas.clientHeight||600;
    let cx=target.x, cy=target.y, span=700; if(pa&&pb&&Math.hypot(pb.x-pa.x,pb.y-pa.y)<1500){ cx=(pa.x+pb.x)/2; cy=(pa.y+pb.y)/2; span=Math.max(700, Math.hypot(pb.x-pa.x,pb.y-pa.y)+520); }
    const sx=Math.min(W,H)/span; const k=V.playing?0.15:1; V.cx+= (cx-V.cx)*k; V.cy+=(cy-V.cy)*k; if(!V.zoomed) V.sx+= (sx-V.sx)*k; }
  function fitAll(){ const b=V.bounds, w=V.canvas.clientWidth||800, hh=V.canvas.clientHeight||600; V.sx=Math.min(w/(b[2]-b[0]),hh/(b[3]-b[1]))*0.95; V.cx=(b[0]+b[2])/2; V.cy=(b[1]+b[3])/2; }
  function setMode3d(on){ V.mode3d=on; V.canvas.style.display=on?'none':'block'; V.wrap3d.style.display=on?'block':'none'; $('#m2d').classList.toggle('on',!on); $('#m3d').classList.toggle('on',on);
    if(window.Viewer3D) Viewer3D.setActive(V,on,V.wrap3d); else if(on){ setTimeout(()=>setMode3d(true),300); return; } sizeCanvas(); draw(); }

  // ------------------------------------------------------------------ query / selection
  function applyQuery(q){
    // new names: a = player you watch, vs = opponent, at = block, fs = fight start;  old links: b = block, t = opponent
    V.context=q;
    V.show.coach=false;
    V.coaching=null;
    if(V.heading) {
      const from=q.get('from');
      const back=from?.startsWith('#/library')?from:Library.url('demo',V.stem);
      V.heading.replaceChildren(h('a',{href:back},'← '+(from?'Back to encounters':'Demo encounters')),
        h('b',{},V.meta.map||V.stem),h('span',{class:'mute'},Library.stamp(V.stem)+' · '+Library.origin(V.stem)));
    }
    if(V.playing) pause();
    V.pendingFs=null;
    V.pendingKind=null;
    V.stopAt=null;
    V.bPinned=false;
    V.b=null;
    const at = q.get('at')!=null?+q.get('at'):(q.get('b')!=null&&q.get('t')!=null?+q.get('b'):null), vs = q.get('vs')!=null?+q.get('vs'):(q.get('t')!=null?+q.get('t'):null);
    V.a=V.meta.cols[+q.get('a')]&&q.has('a')?+q.get('a'):(V.meta.rec??0);
    if(vs!=null&&V.meta.cols[vs]){ V.b=vs; V.bPinned=true; }
    if(at!=null&&Number.isFinite(at)) V.t=Math.max(0,Math.min(V.n-1,at)); else V.t=firstAlive(V.a);
    if(q.has('encounter')&&V.bPinned&&(!pos(V.a,V.t)||!pos(V.b,V.t))){
      const start=Math.max(0,Number(q.get('encounter'))), end=Math.min(V.n-1,Number(q.get('end')));
      for(let b=Math.max(start,Math.round(V.t));b<=end;b++){
        if(pos(V.a,b)&&pos(V.b,b)){ V.t=b;break; }
      }
    }
    if(!EMBED&&q.has('lesson')){
      const example=Coach.examples.find(item=>item.stem===V.stem&&item.pov===V.a&&item.subject===V.b&&item.decision===Number(q.get('lesson')));
      if(example){
        V.t=example.decision;
        V.coaching={a:V.a,b:V.b,example,plan:Coach.getPlan(coachInput(example.decision,true))};
        V.show.coach=true;
      }
    }
    if(q.get('fs')!=null) V.pendingFs=+q.get('fs');
    if(q.get('k')) V.pendingKind=q.get('k');
    // clip=s-e: loop that stretch (Swipe page): play from s, hold the last frame a moment, start again
    V.lvOverride = q.get('lv')&&LV[q.get('lv')] ? q.get('lv') : null;
    if(q.get('clip')){ const [cs,ce]=q.get('clip').split('-').map(Number); if(isFinite(cs)&&isFinite(ce)&&ce>cs){ V.clip=[Math.max(0,cs),Math.min(V.n-1,ce)]; V.t=V.clip[0]; V.stopAt=null; V.holdUntil=0; if(!V.playing) setTimeout(()=>{ if(V&&!V.playing) toggle(); },50); } } else V.clip=null;
    if(!V.bPinned) autoB();
    if(q.get('cam')&&window.Viewer3D) Viewer3D.setCamera(q.get('cam'));
    if(EMBED){ V.show.arrows=false; V.reviewCues=[]; V.selectedCue=null; V.cueRevision=(V.cueRevision||0)+1; } else { pairChanged(); loadMoments(); } frame();
    if(q.get('m')==='3d') setMode3d(true); else if(EMBED&&V.mode3d) setMode3d(false); else draw();
    if(EMBED&&V.clip){
      V.replayHash=location.hash;
      parent.postMessage({replayReady:true,replayHash:V.replayHash},location.origin);
    }
  }
  function firstAlive(c){ let first=-1; for(let i=0;i<V.n;i+=4){ const xa=V.T.x[i*V.m+c]; if(xa===-32768) continue; if(first<0) first=i; const ya=V.T.y[i*V.m+c];
      for(let k=0;k<V.m;k++){ if(k===c||V.meta.cols[k].team===V.meta.cols[c].team) continue; const xb=V.T.x[i*V.m+k]; if(xb===-32768) continue; if(Math.hypot(xb-xa,V.T.y[i*V.m+k]-ya)<900) return Math.min(V.n-1,i); } }
    return first<0?0:first; }
  function autoB(){ const pa=pos(V.a,V.t); if(!pa) return false; const ta=V.meta.cols[V.a].team; let best=null,bd=1e9;
    V.meta.cols.forEach((c,i)=>{ if(i===V.a||c.team===ta) return; const p=pos(i,V.t); if(!p) return; const d=Math.hypot(p.x-pa.x,p.y-pa.y)*(i===V.b?0.8:1); if(d<bd){bd=d;best=i;} });
    if(best!=null&&best!==V.b){ V.b=best; return true; } return false; }
  function setA(c){ if(c===V.a) return; V.a=c; V.bPinned=false; V.mi=-1; autoB(); pairChanged(); loadMoments(); draw(); }
  function setB(c){ if(c==null||c<0){ V.bPinned=false; autoB(); } else { V.b=c; V.bPinned=true; } pairChanged(); draw(); }
  async function loadLevels(){ if(V.levels!==undefined) return; V.levels=null; try{ const v=V, levels=await api('demolevels/'+encodeURIComponent(v.stem)); if(V!==v) return; v.levels=levels; paintInfo(); draw(); }catch(e){} }
  function levelOf(col){ return V.levels&&V.levels.players.find(p=>p.col===col); }
  function pairChanged(){ loadLevels(); V.pair=null; V.intent=null; V.opt=null; V.sim=null; loadPair(); loadIntent(); loadOptions(); paintInfo(); }
  async function loadPair(){ if(V.a==null||V.b==null) return; const v=V, key=V.a+'/'+V.b; try{ const p=await api('pair/'+encodeURIComponent(V.stem)+'/'+key); if(V===v&&V.a+'/'+V.b===key){V.pair=p; paintInfo(); drawDetails();} }catch(e){} }
  async function loadIntent(){ if(V.a==null||V.b==null) return; const v=V, key=V.a+'/'+V.b; try{ const p=await api('intent/'+encodeURIComponent(V.stem)+'/'+key); if(V===v&&V.a+'/'+V.b===key){ V.intent=p; draw(); paintInfo(); } }catch(e){} }
  let optTimer=null;
  function loadOptions(){ clearTimeout(optTimer); if(!V.show.options||V.playing||V.a==null||V.b==null) return; optTimer=setTimeout(async()=>{
      const pa=pos(V.a,V.t), pb=pos(V.b,V.t); if(!pa||!pb||Math.hypot(pa.x-pb.x,pa.y-pb.y)>600||V.meta.cols[V.a].cls!==8){ V.opt=null; paintInfo(); draw(); return; }
      const blk=Math.round(V.t), key=V.a+'/'+V.b+'/'+blk; try{ const o=await api('options/'+encodeURIComponent(V.stem)+'/'+key); if(V.a+'/'+V.b+'/'+Math.round(V.t)===key && !V.playing){ V.opt=o; paintInfo(); draw(); } }catch(e){} }, 180); }

  // ------------------------------------------------------------------ playback
  function toggle(){ V.playing=!V.playing; V.last=performance.now(); $('#play').textContent=V.playing?'❚❚':'▶'; if(V.playing){ V.opt=V.sim?V.opt:null; requestAnimationFrame(tick);} else onPause(); }
  function pause(){ if(V.playing){ V.playing=false; $('#play').textContent='▶'; onPause(); } }
  function tick(now){ if(!V||!V.playing) return; const dt=(now-V.last)/1000; V.last=now; V.t+=dt*V.speed/V.bs;
    if(!V.clip&&V.t>=V.n-1){V.t=V.n-1; pause(); }
    if(V.stopAt!=null&&V.t>=V.stopAt){ V.t=V.stopAt; V.stopAt=null; pause(); }
    if(V.clip&&V.noLoop&&V.t>=V.clip[1]){ V.t=V.clip[1]; pause(); }
    if(V.clip&&V.t>=V.clip[1]){ if(!V.holdUntil) V.holdUntil=now+900; V.t=V.clip[1]; if(now>=V.holdUntil){ V.t=V.clip[0]; V.holdUntil=0; if(EMBED) parent.postMessage({clipEnd:true,replayHash:V.replayHash},location.origin); } }
    if(V.clip&&V.t<V.clip[0]-2) V.t=V.clip[0];
    if(!V.bPinned && Math.round(V.t)%8===0 && autoB()){ pairChanged(); }
    { const k=Math.floor(V.t/4); if(k!==V._simk){ V._simk=k; paintInfo(); } }
    draw(); if(V.playing) requestAnimationFrame(tick); }
  function setT(t){ V.t=Math.max(0,Math.min(V.n-1,t)); if(!V.bPinned&&autoB()) pairChanged(); else loadOptions(); draw(); paintInfo(); }
  function onPause(){ if(!V.sim){ loadOptions(); } paintInfo(); draw(); overlays.forEach(o=>o.onPause&&o.onPause(V)); }
  function clickCanvas(e){ const r=V.canvas.getBoundingClientRect(); const wx=sx2w(e.clientX-r.left), wy=sy2w(e.clientY-r.top); let best=null,bd=60/V.sx;
    V.meta.cols.forEach((c,i)=>{ const p=pos(i,V.t); if(!p) return; const d=Math.hypot(p.x-wx,p.y-wy); if(d<bd){bd=d;best=i;} });
    if(best==null) return; if(V.meta.cols[best].team!==V.meta.cols[V.a].team) setB(best); else setA(best); }

  // ------------------------------------------------------------------ moments (left)
  async function loadMoments(){ const v=V,a=V.a; V.moments=[]; V.dlv={}; V.mloaded=false; V.mfailed=false; V.mi=-1; paintSide(); try{ const m=await api('moments/'+encodeURIComponent(V.stem)+'/'+a); if(V!==v||V.a!==a) return; V.moments=m; }catch(e){ if(V!==v||V.a!==a) return; V.moments=[]; V.mfailed=true; } V.mloaded=true;
    try{ const L=await api('dlevels/'+encodeURIComponent(V.stem)+'/'+a); if(V.a===a){ V.dlv=L; paintInfo(); } }catch(e){ V.dlv={}; }
    if(V.pendingFs!=null){ const k=V.moments.findIndex(m=>m.kind==='fight'&&m.b===V.pendingFs); V.pendingFs=null; if(k>=0){ V.mfilter.add('fight'); selectMoment(k,true); } }
    else if(V.pendingKind){ const kind=V.pendingKind; V.pendingKind=null; if(MK[kind]){ V.mfilter=new Set([kind]); const k=V.moments.findIndex(m=>MK[kind].test(m)&&m.b>=V.t-30); if(k>=0) selectMoment(k); } }
    paintSide(); draw(); }
  const visible = () => V.moments.map((m,i)=>[m,i]).filter(([m])=>[...V.mfilter].some(k=>MK[k]&&MK[k].test(m)));
  function nearestMoment(b, tol){ let best=null, bd=tol; for(const [m] of visible()){ const d=Math.abs(m.b-b); if(d<bd){bd=d;best=m;} } return best; }
  function stepMoment(d){ const L=visible(); if(!L.length) return; let k=L.findIndex(([m,i])=>i===V.mi); if(k<0){ k=d>0?L.findIndex(([m])=>m.b>V.t+2):(()=>{ let j=-1; L.forEach(([m],q)=>{ if(m.b<V.t-2) j=q; }); return j; })(); if(k<0) k=d>0?0:L.length-1; } else k=Math.max(0,Math.min(L.length-1,k+d)); selectMoment(L[k][1]); }
  function selectMoment(i, noplay){ const m=V.moments[i]; if(!m) return; V.mi=i; V.sim=null;
    if(m.vs!=null&&m.vs>=0){ V.b=m.vs; V.bPinned=true; }
    pairChanged();
    if(m.kind==='fight'){ V.t=m.b; V.stopAt=null; pause(); }
    else { let e=m.b-1; const who=[V.a].concat(m.vs!=null&&m.vs>=0?[m.vs]:[]); while(e>m.b-30&&!who.every(c=>pos(c,e))) e--;          // stop on the last frame where both are alive
      V.t=Math.max(0,e-24); V.stopAt=Math.max(0,e); if(!noplay&&!V.playing) toggle(); }          // stop ON the stab frame: both players and the arrows still visible
    V.follow=true; V.zoomed=false; $('#bfollow')&&$('#bfollow').classList.add('on'); frame(); paintSide(); draw();
    const row=$('#mrow'+i); if(row) row.scrollIntoView({block:'nearest'}); }
  function paintSide(){ const el=V&&V.side; if(!el) return; el.innerHTML=''; const cols=V.meta.cols, c=cols[V.a];
    // who you watch
    const sel=h('select',{style:'width:100%',onchange:e=>setA(+e.target.value)}, [...cols.keys()].sort((x,y)=>cols[x].team-cols[y].team||cols[y].alive_s-cols[x].alive_s).map(i=>{ const k=killsOf(i); return h('option',{value:i,selected:i===V.a},`${cols[i].name} · ${CLS[cols[i].cls]||'?'} · ${k.k}–${k.d}${k.s?' · '+k.s+'★':''}${cols[i].recorder?' · POV':''}`); }));
    el.append(h('div',{class:'legend'},'Watching'), sel, c&&c.sid?h('a',{class:'link',style:'font-size:12px',href:Library.url('player',c.sid,{cls:pos(V.a,V.t)?.cls||c.cls})},'→ '+c.name+'’s player page'):null);
    // filter chips with counts
    const cnt=k=>V.moments.filter(MK[k].test).length;
    const chips=h('div',{class:'chips'}); for(const k of Object.keys(MK)){ const n=cnt(k); if(!n&&!V.mfilter.has(k)) continue;
      chips.append(h('button',{class:'chip2'+(V.mfilter.has(k)?' on':''),style:`--c:${MK[k].col}`,onclick:e=>{ if(e.shiftKey||e.ctrlKey){ V.mfilter=new Set([k]); } else if(V.mfilter.has(k)) V.mfilter.delete(k); else V.mfilter.add(k); paintSide(); draw(); }}, MK[k].label+' ', h('b',{},n))); }
    el.append(h('div',{class:'legend',style:'margin-top:10px'},'Moments — click a type to show / hide it (shift-click: only this type)'), chips);
    const list=h('div',{class:'mlist'}); const L=visible();
    if(!V.moments.length) list.append(h('div',{class:'legend',style:'padding:8px'}, V.mfailed?'Could not load the moments of this demo. Reload the page to try again.':V.mloaded?`No stabs, swings, deaths or fights for ${c?c.name:'this player'} in this demo — pick another player above (the list shows class and kills).`:'loading moments…'));
    else if(!L.length) list.append(h('div',{class:'legend',style:'padding:8px'},'nothing of the selected types for '+(c?c.name:'?')+' in this demo'));
    for(const [m,i] of L){ list.append(h('div',{id:'mrow'+i,class:'mrow'+(i===V.mi?' on':''),onclick:()=>selectMoment(i)}, h('span',{class:'mdot',style:`background:${momentColor(m)}`}), h('span',{class:'mono mute'},tm(m.b*V.bs)), h('span',{class:'grow'},momentText(m)), (m.vs!=null&&m.vs>=0&&(m.lvl||m.kind==='fight'))?flagBtn({stem:V.stem, a:V.a, vs:m.vs, b:m.b, kind:'moment', shown:m.kind==='fight'?((m.tags||[])[0]||''):(m.lvl||'')}):null, m.keys==='decoded'&&m.kind==='stab'?h('span',{class:'tag',title:'technique read from keys decoded from his movement (he did not record this demo)'},'decoded'):null)); }
    el.append(list);
    el.append(h('div',{class:'legend',style:'margin-top:6px'},'Normal stab = he was not watching you. Trickstab = he was looking at you in the last second. “He was level …” = how he moved in the 1.5 s before it.'));
    termify(el); }
  function killsOf(i){ let k=0,d=0,s=0; for(const e of V.meta.events){ if(e.t!=='death') continue; if(e.a===i&&e.v!==i){k++;if(e.stab)s++;} if(e.v===i)d++; } return {k,d,s}; }
  const tm=s=>Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0');

  // ------------------------------------------------------------------ this moment (right)
  // knife cooldown (0.8 s after a swing), only for the recording spy: his presses are the only ones we have. Presses with a gun / sapper out are dropped on the server when the weapon is known (pstate).
  function knifeIn(){ const P=V.meta.presses; if(!P||!P.length||V.meta.rec!==V.a||V.meta.cols[V.a].cls!==8) return null; let lo=0,hi=P.length-1,k=-1; const t=V.t; while(lo<=hi){ const m=(lo+hi)>>1; if(P[m]<=t){k=m;lo=m+1;} else hi=m-1; } if(k<0) return 0; return Math.max(0, 0.8-(t-P[k])*V.bs); }
  // matador cue (TODO 8): a W/S player coming straight at you. Early on purpose: 'get ready' from 1.5 s before he is in reach, 'start now' from 0.7 s.
  function matRow(mb){ const I=V.intent; if(!I||!I.b_mat) return ''; const si=Math.min(I.b_mat.length-1, Math.max(0,Math.floor(Math.round(V.t)/I.stride))); const t=I.b_mat[si]; if(t==null||t<0) return '';
    const L=levelOf(V.b), lab=L&&((L.here&&L.here.label)||(L.corpus&&L.corpus.label)); const ws=(mb&&mb.code==='0'), known=counterCode(lab)==='0';
    if(!ws&&!known&&mb) return '';                                         // he is strafing (a level we can read) and is not a W/S player: no matador
    const now=t<=7, sure=ws||known;
    return h('div',{class:'nowrow',style:`background:${now?'#fde68a':'#fef3c7'};border-radius:4px;padding:2px 4px`,title:'Matador: one way, then the other, shallow. Against W/S players (level 0/2). Shown early on purpose.'},
      h('span',{class:'k'},'matador'), h('span',{}, h('b',{}, now?'start now':'get ready'), ` — he reaches you in ${(t/10).toFixed(1)} s`, sure?'':h('span',{class:'mute'},' (not sure he is W/S: no strafe to read yet)'))); }
  function stateRow(ci,label){ const t=stateText(ci,V.t); if(!t) return ''; return h('div',{class:'nowrow',title:'from the demo: active weapon, cloak, disguise, Dead Ringer and the knife\'s raised hand'}, h('span',{class:'k'},label), h('span',{},t)); }
  function knifeRow(){ const r=knifeIn(); if(r==null) return ''; return h('div',{class:'nowrow',title:V.meta.knife_known?'0.8 s after each attack press of the recorder made with the knife out':'0.8 s after each attack press of the recorder (weapon unknown in this demo, so gun presses count too)'}, h('span',{class:'k'},'knife'), r>0?h('span',{style:'color:#d64545'},`swinging — ready in ${r.toFixed(1)} s`):h('span',{style:'color:#1d8a5a'},'ready')); }
  function reactionPanel(start,end){
    if(EMBED||V.meta.rec!==V.a||!Number.isInteger(start)||!Number.isInteger(end)||start>=end) return null;
    const v=V, key=[v.a,v.b,start,end].join('/');
    const record=(v.reactions??=new Map());
    const status=record.get(key);
    const panel=v.reactionPanel;
    if(panel?.key===key&&panel.status===status) return panel.node;
    const sum=counts=>Object.values(counts||{}).reduce((total,n)=>total+n,0);
    const details=h('details',{class:'card coaching',open:panel?.key===key&&panel.node.open},
      h('summary',{},'How might this opponent react?'));
    v.reactionPanel={key,status,node:details};
    details.addEventListener('toggle',async ()=>{
      if(!details.open||record.has(key)) return;
      record.set(key,{loading:true});
      details.append(h('p',{class:'mute'},'Looking for a lateral knife approach…'));
      try { record.set(key,{data:await api('reaction/'+encodeURIComponent(v.stem)+'/'+key)}); }
      catch { record.set(key,{error:true}); }
      if(V===v) paintInfo();
    });
    const r=status?.data;
    if(status?.loading) details.append(h('p',{class:'mute'},'Looking for a lateral knife approach…'));
    if(status?.error) details.append(h('p',{class:'mute'},'Response cues are unavailable.'));
    if(status&&'data' in status&&!r) details.append(h('p',{class:'mute'},'No clear lateral knife approach in this encounter.'));
    if(!r) return details;
    const seek=h('button',{type:'button',onclick:()=>{ pause(); V.stopAt=null; setT(r.block); }},'Jump to cue at '+tm(r.block*v.bs));
    const play=h('button',{type:'button',onclick:()=>{
      pause(); setT(r.block); V.stopAt=Math.min(v.n-1,r.block+Math.round(r.horizon_s/v.bs)); toggle();
    }},'Play recorded response');
    details.append(
      h('p',{},'You start closing in sideways with your knife out. Watch how he moves over the next '+r.horizon_s.toFixed(2)+' seconds.'),
      h('div',{class:'row wrap'},seek,play),
      h('p',{class:'legend'},'Earlier comparable approaches to this opponent in this demo · '+sum(r.opponent)+' readable out of '+r.opponent_opportunities),
      h('ul',{},r.branches.map(branch=>h('li',{},h('b',{},branch.cue),' ',branch.guidance,
        sum(r.opponent)?h('div',{class:'legend'},r.opponent[branch.response]+' of '+sum(r.opponent)+' earlier readable responses'):null,
        sum(r.population)?h('div',{class:'legend'},r.population[branch.response]+' of '+sum(r.population)+' comparable responses in the corpus'):null))),
      h('p',{class:'legend'},sum(r.first_response)&&sum(r.later_responses)
        ? 'Turned inward on '+r.first_response.turns_inward+' of '+sum(r.first_response)+' first approaches and '+r.later_responses.turns_inward+' of '+sum(r.later_responses)+' later approaches. Those observations do not establish adaptation.'
        : 'Too few comparable responses to judge whether his reaction changes after seeing the approach.'));
    return details;
  }

  function paintInfo(){ const el=V&&V.info; if(!el) return; el.innerHTML=''; const cols=V.meta.cols, A=cols[V.a];
    const ta=A.team; const enemies=[...cols.keys()].filter(i=>cols[i].team!==ta&&cols[i].team>=2).sort((x,y)=>(V.dlv[y]&&!V.dlv[y].overall?1:0)-(V.dlv[x]&&!V.dlv[x].overall?1:0)||cols[y].alive_s-cols[x].alive_s);
    el.append(h('div',{class:'row'}, h('span',{class:'legend'},'Against'), h('select',{class:'grow',onchange:e=>setB(e.target.value===''?null:+e.target.value)}, h('option',{value:'',selected:!V.bPinned},'nearest enemy (auto)'), enemies.map(i=>{
      const p=pos(i,V.t), L=profileLevel(i);
      const label=L?' · '+lvName(L.level)+(L.sure?'':' ?')+(L.overall&&!L.confirmedProfile?' (other demos)':''):'';
      return h('option',{value:i,selected:V.bPinned&&i===V.b},`${cols[i].name} (${CLS[p?.cls ?? cols[i].cls]||'?'})${label}${p?'':' · dead now'}`);
    }))));
    if(V.b==null){ el.append(h('div',{class:'card now'},h('div',{class:'mute'},'No enemy selected / alive.'))); return; }
    const B=cols[V.b], L=profileLevel(V.b); const card=h('div',{class:'card now'});
    { const pc=pos(V.b,V.t); card.append(h('div',{class:'nowt'}, h('b',{style:`color:${TEAM_COL[B.team]}`},B.name), ' ', h('span',{class:'mute'},'('+(CLS[(pc&&pc.cls)||B.cls]||'?')+')'))); }
    const block=V.context?.get('encounter');
    const clipRead=V.context?.get('read');
    const selected=block!=null&&V.context?.get('vs')===String(V.b)&&V.context?.get('a')===String(V.a);
    const read=selected&&LV[clipRead]?clipRead:null;
    const linkedClass=Number(V.context?.get('subjectClass'));
    const subjectClass=(selected&&CLS[linkedClass]?linkedClass:null)||pos(V.b,V.t)?.cls||B.cls;
    const subject=h('section',{class:'card encounter-read'},
      h('h2',{},'This encounter'),
      h('div',{class:'participant-heading'},h('span',{},'Opponent'),h('b',{},B.name),h('span',{class:'mute'},CLS[subjectClass]||'')),
      h('div',{class:'participant-heading'},h('span',{},'POV'),h('b',{},A.name)),
      selected?h('p',{class:'legend'},'Starts at '+tm(Number(block)*V.bs)+' · '+({won:'Opponent won',lost:'Opponent lost',neutral:'No kill'}[V.context.get('outcome')]||'No kill')):null,
      read?h('p',{},lvChip(read),' ',LV[read].plain):
        selected?h('p',{class:'mute'},'No clear movement read for this encounter.'):null,
      B.sid?h('a',{href:Library.url('player',B.sid,{cls:subjectClass})},'All demos for '+B.name):null);
    if(selected) el.append(subject);
    if(selected&&V.context.has('end')){
      const reaction=reactionPanel(Number(block),Math.min(V.n,Number(V.context.get('end'))));
      if(reaction) el.append(reaction);
    }
    if(L){ const lv=LV[L.level]||{};
      card.append(h('h2',{},(L.overall||L.confirmedProfile?'All demos':'This demo')+' · '+(CLS[subjectClass]||'Unknown class')));
      card.append(h('div',{class:'lvhead',style:`--c:${lvCol(L.level)}`}, h('span',{class:'lvtag'},lv.tag||L.level), h('div',{}, h('b',{},lvName(L.level)), L.sure?'':h('span',{class:'unsure'},' unsure'), L.confirmedProfile?null:flagBtn({stem:V.stem, a:V.a, vs:V.b, b:Math.round(V.t), kind:'demo_level', shown:L.level}), h('div',{class:'mute'},lv.plain||''))),

        L.confirmedProfile?h('div',{class:'legend',style:'margin-top:8px'},'Confirmed player profile',L.why.length?' · Automatic reads below':''):
        L.overall?h('div',{class:'legend',style:'margin-top:8px'},`${A.name} never got close to him in this demo; this is his level from his other demos.`):h('div',{class:'legend',style:'margin-top:8px'},`Why (${L.n} time${L.n>1?'s':''} ${A.name} met him in this demo; how he moved in the 1.5 s before each):`));
      { const M=dlevel(V.b); if(M&&M.moment) card.append(h('div',{class:'legend',style:'margin-top:4px'},'At the clicked moment he moved like ',lvChip(M.level),' (the label on the map shows this moment).')); }
      const ul=h('div',{class:'why'}); const KN={stab:'stab',swing:'swing',fight:'fight'};
      for(const w of L.why){ ul.append(h('div',{class:'whyrow',onclick:()=>{ V.stopAt=null; pause(); setT(Math.max(0,w.b-(w.kind==='fight'?0:22))); }}, h('span',{class:'mono mute'},tm(w.b*V.bs)), h('span',{},KN[w.kind]||w.kind), h('span',{class:'lvchip',style:`--c:${lvCol(w.lvl)}`},lvName(w.lvl)), flagBtn({stem:V.stem, a:V.a, vs:V.b, b:w.b, kind:'why', shown:w.lvl}))); }
      if(L.why.length) card.append(h('details',{},h('summary',{},'Supporting moments'),ul));
      if(!L.sure&&!L.overall) card.append(h('div',{class:'legend'},'Unsure = too few encounters, or they disagree.'));
    } else card.append(h('div',{class:'mute',style:'margin-top:6px'}, V.mfailed?'Could not load his movement in this demo.':V.stem.startsWith('tf2bot_')?'Scripted defender. Levels are not read for TF2 bot runs.':V.mloaded?`${A.name} never got close to him in this demo (no stab, swing or fight), and he has no level from other demos yet.`:'…'));
    const pa=me(V.t), pb=pos(V.b,V.t);
    if(pa&&pb){ const d=Math.hypot(pb.x-pa.x,pb.y-pa.y); const brg=Math.atan2(pa.y-pb.y,pa.x-pb.x)*180/Math.PI; const rear=Math.abs(((pb.yaw-brg+540)%360)-180);
      const where = rear>=90?'behind him':rear>=60?'at his side':'in front of him'; const ok=rear>90&&d<90;
      card.append(h('div',{class:'nowrow',style:'margin-top:8px'}, h('span',{class:'k'},A.name+' is'), h('span',{id:'youare'}))); }
    card.append(stateRow(V.b,'he has'), stateRow(V.a,V.meta.rec===V.a?'you have':A.name+' has'), knifeRow());           // cloak, disguise, Dead Ringer, weapon, raised hand; knife cooldown (pstate.bin)
    if(B.cls===8&&A.cls===8) card.append(spyVsSpyLine());
    if(!EMBED) el.append(coachingPanel());
    el.append(card);
    // every opponent of the watched player in this demo with his level (click = watch the fight against him)
    { const met=enemies.filter(i=>profileLevel(i)); if(met.length){ const box=h('div',{class:'card',style:'margin-top:8px'}, h('div',{class:'legend'},`Opponents of ${A.name} in this demo (level here; faded = from other demos only):`));
      for(const i of met){ const L=profileLevel(i); box.append(h('div',{class:'opprow',style:L.overall?'opacity:.6':'',onclick:()=>{ setB(i); const w=(L.why||[])[0]; if(w){ V.stopAt=null; pause(); setT(Math.max(0,w.b-(w.kind==='fight'?0:22))); } }},
        h('span',{class:'grow'},cols[i].name+' ',h('span',{class:'mute'},CLS2[cols[i].cls]||'')), h('span',{class:'lvchip',style:`--c:${lvCol(L.level)};flex:none;white-space:nowrap`,title:L.sure?'':UNSURE_TIP},lvName(L.level)+(L.sure?'':' ?')))); }
      el.append(box); } }
    // fight context
    const fm=V.moments.find(m=>m.kind==='fight'&&m.vs===V.b&&m.b<=V.t&&m.e>=V.t);
    if(fm&&!selected) el.append(h('div',{class:'card'}, h('h3',{},'This encounter'), h('div',{},'Over the whole fight he moved like ', fm.tags[0]&&LV[fm.tags[0]]?lvChip(fm.tags[0]):'no clear level', fm.tags[0]&&LV[fm.tags[0]]&&LV[fm.tags[0]].counter?` → ${LV[fm.tags[0]].counter}`:''), h('div',{class:'legend'},`${tm(fm.b*V.bs)}–${tm(fm.e*V.bs)} · ${fm.outcome==='won'?A.name+' won':fm.outcome==='lost'?A.name+' lost':'no kill'}`)));
    el.append(h('a',{href:Library.url('demo',V.stem,{col:V.b,cls:subjectClass}),style:'font-size:12px;display:block;margin:4px 2px'},'everyone in this demo and their levels →'));
    // details: graphs + kill feed (closed)
    const det=h('details',{class:'card',ontoggle:e=>{ V.details=e.target.open; drawDetails(); }}, h('summary',{},'Details: distance, angle, keys'), h('div',{class:'graphs',id:'graphs'}, G.map(g=>h('div',{},h('div',{class:'legend'},g.name), h('canvas',{id:'g_'+g.id}))), ['keysA','keysB'].map(k=>h('div',{},h('div',{class:'legend',id:'lg_'+k}), h('canvas',{id:'g_'+k})))));
    if(V.details) det.open=true; el.append(det);
    termify(el); if(V.details) requestAnimationFrame(drawDetails); }
  function simulate(o){ if(V.sim&&V.sim.technique===o.technique){ V.sim=null; pause(); paintInfo(); draw(); return; }
    V.sim={technique:o.technique, path:o.path, s0:V.opt.s0, first:o.first}; V.t=V.opt.s0; V.stopAt=Math.min(V.n-1,V.opt.s0+o.path.length-1); $('#spd').value='0.5'; V.speed=0.5; if(!V.playing) toggle(); paintInfo(); }

  // ------------------------------------------------------------------ drawing (2D)
  function draw(){ if(!V) return; if(V.follow) frame(); hudText(); drawTL(); if(V.details) drawDetails(); if(V.mode3d){ if(window.Viewer3D) Viewer3D.update(V); return; }
    const c=V.canvas, ctx=c.getContext('2d'), d=devicePixelRatio||1, W=c.clientWidth, H=c.clientHeight; ctx.setTransform(d,0,0,d,0,0); ctx.clearRect(0,0,W,H);
    const dark=matchMedia('(prefers-color-scheme:dark)').matches; ctx.fillStyle=dark?'#101216':'#dde1e8'; ctx.fillRect(0,0,W,H); const col={floor:dark?'#262a33':'#ffffff',wall:dark?'#9aa4b5':'#4a505c',ink:dark?'#e8eaee':'#16181d',mute:dark?'#98a2b3':'#667085'};
    const tx=x=>(x-V.cx)*V.sx+W/2, ty=y=>-(y-V.cy)*V.sx+H/2; const pa=pos(V.a,V.t), pb=V.b!=null?pos(V.b,V.t):null; LBL.length=0;
    const mp=V.map; const zref=pa?.z??pb?.z??null;
    if(mp){ ctx.fillStyle=col.floor; ctx.beginPath(); for(const f of mp.floors){ const p=f[1]; if(zref!=null&&f[0]!=null&&Math.abs(f[0]-zref)>260) continue; let ok=false; for(let j=0;j<p.length;j+=2){ const sx=tx(p[j]),sy=ty(p[j+1]); if(sx>-50&&sx<W+50&&sy>-50&&sy<H+50){ok=true;break;} } if(!ok) continue; ctx.moveTo(tx(p[0]),ty(p[1])); for(let j=2;j<p.length;j+=2) ctx.lineTo(tx(p[j]),ty(p[j+1])); ctx.closePath(); } ctx.fill();
      ctx.strokeStyle=col.wall; ctx.lineWidth=1.2; ctx.globalAlpha=.7; ctx.beginPath(); for(const w of mp.walls){ if(w[5]-w[4]<24) continue; if(zref!=null&&(w[4]>zref+90||w[5]<zref+10)) continue; const a=tx(w[0]),b=ty(w[1]),cc=tx(w[2]),dd=ty(w[3]); if((a<-20&&cc<-20)||(a>W+20&&cc>W+20)||(b<-20&&dd<-20)||(b>H+20&&dd>H+20)) continue; ctx.moveTo(a,b); ctx.lineTo(cc,dd);} ctx.stroke(); ctx.globalAlpha=1; }
    // his back: where a stab works (only when close)
    if(pa&&pb&&Math.hypot(pb.x-pa.x,pb.y-pa.y)<400){ const rad=90*V.sx; ctx.save(); ctx.translate(tx(pb.x),ty(pb.y)); const back=-pb.yaw*Math.PI/180+Math.PI; ctx.fillStyle='rgba(124,58,237,.13)'; ctx.beginPath(); ctx.moveTo(0,0); ctx.arc(0,0,rad,back-Math.PI/2,back+Math.PI/2); ctx.closePath(); ctx.fill(); ctx.restore(); }
    // others: small and quiet
    const cols=V.meta.cols;
    for(let i=0;i<cols.length;i++){ if(i===V.a||i===V.b) continue; const p=pos(i,V.t); if(!p) continue; const x=tx(p.x),y=ty(p.y), r=Math.max(4,16*V.sx), tc=TEAM_COL[cols[i].team]||'#888';
      const sti=STB(i,V.t); const ghost=sti!=null&&(sti&40); ctx.globalAlpha=ghost?.18:.45; if(V.show.arrows&&pa&&cols[i].team!==cols[V.a].team&&Math.hypot(p.x-pa.x,p.y-pa.y)<900){ const fp=path(i,V.t,17); arrow2d(ctx, fp.map(q=>[tx(q.x),ty(q.y)]), tc, 2, false, ''); ctx.globalAlpha=.45; }
      ctx.globalAlpha=ghost?.18:.45; ctx.fillStyle=tc; ctx.beginPath(); ctx.arc(x,y,r,0,7); ctx.fill(); const a=-p.yaw*Math.PI/180; ctx.strokeStyle=tc; ctx.lineWidth=1.5; ctx.beginPath(); ctx.moveTo(x,y); ctx.lineTo(x+Math.cos(a)*(r+8),y+Math.sin(a)*(r+8)); ctx.stroke(); ctx.globalAlpha=1;
      if(V.show.nearby&&V.sx>0.35) LBL.push({x,y:y-r,text:cols[i].name+' · '+(CLS2[p.cls]||''),col:col.mute,priority:0}); }
    // trails (last 0.7 s), faint: where the two of you came from
    for(const ci of [V.b,V.a]){ if(ci==null) continue; const p=pos(ci,V.t); if(!p) continue; const tc=roleColor(ci,V.b,V.a,cols[ci].team);
      const tr=activeCoaching()&&V.show.coach?[]:path(ci,V.t,12,true); if(tr.length>1){ ctx.strokeStyle=tc; ctx.globalAlpha=.3; ctx.lineWidth=2; ctx.setLineDash([2,4]); ctx.beginPath(); tr.forEach((q,k)=>k?ctx.lineTo(tx(q.x),ty(q.y)):ctx.moveTo(tx(q.x),ty(q.y))); ctx.stroke(); ctx.setLineDash([]); ctx.globalAlpha=1; } }
    // coach overlay part 1: the dotted line for the stab of his level (+ his two spots for a level 3)
    if(V.show.coach&&pa&&pb){ const C=counterPath(); if(C) arrow2d(ctx,C.pts.map(q=>[tx(q[0]),ty(q[1])]),C.col,3,true,C.label,C.sharp); }
    // A and B on top
    for(const ci of [V.b,V.a]){ if(ci==null) continue; const p=pos(ci,V.t); if(!p) continue; const x=tx(p.x),y=ty(p.y), r=Math.max(7,24*V.sx), tc=roleColor(ci,V.b,V.a,cols[ci].team);
      const sb=STB(ci,V.t); const ghost=sb!=null&&(sb&40);
      ctx.globalAlpha=(V.sim&&ci===V.a)?.3:(ghost?.35:1); const a=-p.yaw*Math.PI/180; ctx.fillStyle=tc+'26'; ctx.beginPath(); ctx.moveTo(x,y); ctx.arc(x,y,Math.max(40,170*V.sx),a-Math.PI/4,a+Math.PI/4); ctx.closePath(); ctx.fill();
      ctx.fillStyle=tc; ctx.beginPath(); ctx.arc(x,y,r,0,7); ctx.fill(); ctx.strokeStyle=col.ink; ctx.lineWidth=ci===V.a?3:2; ctx.beginPath(); ctx.arc(x,y,r+3,0,7); ctx.stroke();
      ctx.strokeStyle=tc; ctx.lineWidth=2.5; ctx.beginPath(); ctx.moveTo(x,y); ctx.lineTo(x+Math.cos(a)*(r+14),y+Math.sin(a)*(r+14)); ctx.stroke();
      ctx.fillStyle='#fff'; ctx.font='bold '+Math.max(9,Math.min(13,r*.75))+'px sans-serif'; ctx.textAlign='center'; ctx.textBaseline='middle'; ctx.fillText(CLS2[p.cls]||'?',x,y+.5); ctx.textBaseline='alphabetic';
      if(V.show.names) LBL.push({x,y:y-r,text:cols[ci].name,col:col.ink,priority:ci===V.b?3:2}); ctx.globalAlpha=1;
      if(sb!=null){ if(sb&64){ ctx.save(); ctx.strokeStyle='#7c3aed'; ctx.lineWidth=3; ctx.beginPath(); ctx.arc(x,y,r+8,0,7); ctx.stroke(); ctx.restore(); }
        const tag=sb&32?'fake death':sb&8?'cloaked':(sb&16?'disguised':'')+(sb&64?((sb&16)?' · ':'')+'hand up':'')+(!(sb&1)&&(sb&6)?((sb&80)?' · ':'')+(sb&2?'melee':'gun'):'');
        if(tag) LBL.push({x,y:y+r+14,text:tag,col:sb&64?'#7c3aed':'#8f9bb3'}); } }
    // coach overlay part 2: short arrow at his side (the way he strafes, as seen from you; longer = longer strafe) and level badges over the heads
    if(V.show.arrows){ if(pa&&pb&&!coachingArrow()){ const S=strafe(V.b,V.a,V.t); if(S&&S.dir) shortArrow2d(ctx, tx(pb.x), ty(pb.y), Math.max(7,24*V.sx), S, dlevel(V.b)?lvCol(dlevel(V.b).level):(TEAM_COL[cols[V.b].team]||'#888')); }
      for(const i of [V.b,V.a]){ if(i==null) continue; const L=dlevel(i); const p=L&&pos(i,V.t); if(!p) continue; const big=i===V.b, r=big?Math.max(7,24*V.sx):Math.max(4,16*V.sx); badge2d(ctx, tx(p.x), ty(p.y)-r-(V.show.names&&(big||V.sx>0.35)?(big?24:18):6), L, big); } }
    const cue=reviewArrow()||(V.show.coach?coachingArrow():null);
    if(cue)arrow2d(ctx,cue.pts.map(p=>[tx(p.x),ty(p.y)]),cue.color,4,false,cue.label);
    if(V.show.coach) for(const track of recordedCoachingTrace()) arrow2d(ctx,track.pts.map(p=>[tx(p.x),ty(p.y)]),track.color,2,false);
    { const av=[]; for(const ci of [V.a,V.b]){ const p=ci!=null?pos(ci,V.t):null; if(p) av.push([tx(p.x),ty(p.y),Math.max(7,24*V.sx)+5]); } placeLabels(ctx, av); }
    // kill / stab flashes
    for(const e of V.meta.events){ const dt=(V.t-e.b)*V.bs; if(dt<-0.1||dt>0.9) continue; const p=pos(e.v,Math.max(0,Math.min(V.n-1,e.b))); if(!p) continue; const a=1-Math.max(0,dt)/0.9;
      if(e.t==='feign'){ ctx.save(); ctx.strokeStyle=`rgba(143,155,179,${a})`; ctx.setLineDash([4,4]); ctx.lineWidth=3; ctx.beginPath(); ctx.arc(tx(p.x),ty(p.y),20+30*(1-a),0,7); ctx.stroke(); ctx.restore(); if(dt>=0){ ctx.fillStyle=`rgba(143,155,179,${a})`; ctx.font='bold 13px sans-serif'; ctx.textAlign='center'; ctx.fillText('FAKE DEATH (Dead Ringer)',tx(p.x),ty(p.y)+44); } continue; } ctx.strokeStyle=e.stab?`rgba(124,58,237,${a})`:`rgba(214,69,69,${a})`; ctx.lineWidth=3; ctx.beginPath(); ctx.arc(tx(p.x),ty(p.y),20+30*(1-a),0,7); ctx.stroke(); if(e.stab&&dt>=0){ ctx.fillStyle=`rgba(124,58,237,${a})`; ctx.font='bold 14px sans-serif'; ctx.textAlign='center'; ctx.fillText('BACKSTAB',tx(p.x),ty(p.y)+44); } }
    overlays.forEach(o=>o.draw&&o.draw(ctx,V,V.t,tx,ty));
  }
  function arrow2d(ctx, pts, color, width, dashed, label, sharp){ if(pts.length<2) return; let L=0; for(let k=1;k<pts.length;k++) L+=Math.hypot(pts[k][0]-pts[k-1][0],pts[k][1]-pts[k-1][1]); if(L<8) return;
    ctx.save(); ctx.strokeStyle=color; ctx.fillStyle=color; ctx.lineWidth=width; ctx.lineCap='round'; ctx.lineJoin='round'; if(dashed) ctx.setLineDash([7,6]);
    ctx.beginPath(); ctx.moveTo(pts[0][0],pts[0][1]); if(sharp) for(let k=1;k<pts.length-1;k++) ctx.lineTo(pts[k][0],pts[k][1]); else for(let k=1;k<pts.length-1;k++){ const mx=(pts[k][0]+pts[k+1][0])/2, my=(pts[k][1]+pts[k+1][1])/2; ctx.quadraticCurveTo(pts[k][0],pts[k][1],mx,my); } const e=pts[pts.length-1]; ctx.lineTo(e[0],e[1]); ctx.stroke(); ctx.setLineDash([]);
    let j=pts.length-2; while(j>0&&Math.hypot(e[0]-pts[j][0],e[1]-pts[j][1])<10) j--; const ang=Math.atan2(e[1]-pts[j][1],e[0]-pts[j][0]); const s=6+width*2.2;
    ctx.beginPath(); ctx.moveTo(e[0]+Math.cos(ang)*s*.6,e[1]+Math.sin(ang)*s*.6); ctx.lineTo(e[0]+Math.cos(ang+2.5)*s,e[1]+Math.sin(ang+2.5)*s); ctx.lineTo(e[0]+Math.cos(ang-2.5)*s,e[1]+Math.sin(ang-2.5)*s); ctx.closePath(); ctx.fill();
    if(label) LBL.push({x:e[0],y:e[1],text:label,col:color,priority:dashed?2:4});
    ctx.restore(); }
  function shortArrow2d(ctx, x, y, r, S, color){ const sp=Math.hypot(S.v.x,S.v.y); if(sp<40) return; const ux=S.v.x/sp, uy=-S.v.y/sp; const len=14+52*Math.min(1,S.secs/1.0);
    const x0=x+ux*(r+7), y0=y+uy*(r+7), x1=x0+ux*len, y1=y0+uy*len; ctx.save(); ctx.strokeStyle='#fff'; ctx.lineWidth=9; ctx.lineCap='round'; ctx.beginPath(); ctx.moveTo(x0,y0); ctx.lineTo(x1,y1); ctx.stroke();
    ctx.strokeStyle=color; ctx.fillStyle=color; ctx.lineWidth=5; ctx.beginPath(); ctx.moveTo(x0,y0); ctx.lineTo(x1,y1); ctx.stroke(); const a=Math.atan2(uy,ux), s=13;
    ctx.beginPath(); ctx.moveTo(x1+Math.cos(a)*s*.7,y1+Math.sin(a)*s*.7); ctx.lineTo(x1+Math.cos(a+2.4)*s,y1+Math.sin(a+2.4)*s); ctx.lineTo(x1+Math.cos(a-2.4)*s,y1+Math.sin(a-2.4)*s); ctx.closePath(); ctx.strokeStyle='#fff'; ctx.lineWidth=2; ctx.stroke(); ctx.fill(); ctx.restore(); }
  function fitText(ctx,text,width){
    if(ctx.measureText(text).width<=width) return text;
    const chars=[...text];
    while(chars.length&&ctx.measureText(chars.join('')+'…').width>width) chars.pop();
    return chars.join('')+'…';
  }
  function readScope(L){
    return (L.moment?'This encounter':L.overall||L.confirmedProfile?'All demos':'This demo')+(L.sure?'':' · Unsure');
  }
  function badge2d(ctx,x,y,L,big){
    const W=V.canvas.clientWidth,H=V.canvas.clientHeight;
    if(x<0||x>W||y<0||y>H||W<24||H<36) return;
    const font='bold '+(big?15:11)+'px sans-serif', subFont='italic 10px sans-serif';
    const text=big?lvName(L.level):(LV[L.level]?.tag||L.level);
    const subtitle=big?readScope(L):'';
    ctx.save();
    ctx.font=font;
    const txt=fitText(ctx,text,W-20), tw=ctx.measureText(txt).width;
    ctx.font=subFont;
    const sub=fitText(ctx,subtitle,W-20), sw=ctx.measureText(sub).width;
    const w=Math.max(tw,sw)+16, hh=big?(sub?32:22):16;
    const left=Math.max(2,Math.min(W-w-2,x-w/2)), top=Math.max(2,Math.min(H-hh-2,y-hh));
    const box=[left,top,left+w,top+hh];
    if(BADGES.some(q=>overlapLabel(box,q))){ ctx.restore();return; }
    BADGES.push(box);
    ctx.globalAlpha=L.sure?1:.8; ctx.fillStyle=lvCol(L.level);
    ctx.beginPath(); ctx.roundRect(left,top,w,hh,5); ctx.fill();
    ctx.globalAlpha=1; ctx.fillStyle='#fff'; ctx.textAlign='center'; ctx.textBaseline='middle';
    ctx.font=font; ctx.fillText(txt,left+w/2,top+(big?11:8));
    if(sub){ ctx.font=subFont; ctx.fillText(sub,left+w/2,top+24); }
    ctx.restore();
  }
  const LBL=[], BADGES=[];
  const overlapLabel=(r,q)=>r[0]<q[2]&&r[2]>q[0]&&r[1]<q[3]&&r[3]>q[1];
  function placeLabels(ctx, avoid){
    const W=V.canvas.clientWidth,H=V.canvas.clientHeight;
    const placed=avoid.map(([x,y,r])=>[x-r,y-r,x+r,y+r]).concat(BADGES);
    BADGES.length=0;
    if(W<24||H<22) return;
    const dark=matchMedia('(prefers-color-scheme:dark)').matches;
    ctx.save();
    ctx.textAlign='left'; ctx.textBaseline='middle';
    for(const L of LBL.sort((a,b)=>(b.priority||1)-(a.priority||1))){
      if(L.x<0||L.x>W||L.y<0||L.y>H) continue;
      ctx.font=L.priority===0?'10px sans-serif':'bold 12px sans-serif';
      const text=fitText(ctx,L.text,Math.min(W-12,175)), w=ctx.measureText(text).width+8, h=18;
      const slots=[[-w/2,-h-8],[10,-h/2],[-w-10,-h/2],[-w/2,-h-28],[10,-h-24],[-w-10,-h-24],[-w/2,36]];
      let box;
      for(const [dx,dy] of slots){
        const x=Math.max(2,Math.min(W-w-2,L.x+dx)), y=Math.max(2,Math.min(H-h-2,L.y+dy));
        const r=[x,y,x+w,y+h];
        if(!placed.some(q=>overlapLabel(r,q))){ box=r;break; }
      }
      if(!box) continue;
      placed.push(box); ctx.globalAlpha=.93; ctx.fillStyle=dark?'#14161a':'#fff';
      ctx.fillRect(box[0],box[1],w,h); ctx.globalAlpha=1;
      ctx.fillStyle=L.col; ctx.fillText(text,box[0]+4,box[1]+h/2);
    }
    ctx.restore();
  }
  function star(ctx,x,y,color){ ctx.save(); ctx.fillStyle=color; ctx.strokeStyle='#fff'; ctx.lineWidth=1.5; ctx.beginPath(); for(let k=0;k<10;k++){ const r=k%2?4:10, a=-Math.PI/2+k*Math.PI/5; ctx.lineTo(x+Math.cos(a)*r,y+Math.sin(a)*r); } ctx.closePath(); ctx.fill(); ctx.stroke(); ctx.restore(); }
  // ---- media player for a Swipe clip (embed only): scrub bar over just the clip with kill marks, restart, -5 s / +5 s, frame step, play / pause, speed, loop on / off
  let playerEl=null, scrubbing=false, tickKey='';
  function buildPlayer(){
    const scrub=h('input',{type:'range',class:'vscrub',min:0,max:1000,step:1,value:0,'aria-label':'Position in the clip'});
    const ticks=h('div',{class:'vticks'}), time=h('span',{class:'mono vptime'}), play=h('button',{type:'button',class:'vpplay',title:'play / pause  (tap space; hold space or W = 2x, hold S = 0.5x, hold A / D = scrub in tiny steps)',onclick:()=>toggle()},'▶');
    const jump=t=>{ if(!V||!V.clip) return; V.sim=null; V.holdUntil=0; setT(Math.max(V.clip[0],Math.min(V.clip[1],t))); };
    const rel=sec=>jump(V.t+sec/V.bs);
    const step=d=>{ if(V&&V.playing) toggle(); jump(Math.round(V.t)+d); };
    let was=false;
    scrub.addEventListener('pointerdown',()=>{ scrubbing=true; was=!!(V&&V.playing); if(was) toggle(); });
    scrub.addEventListener('input',()=>{ if(V&&V.clip) jump(V.clip[0]+(V.clip[1]-V.clip[0])*scrub.value/1000); });
    const release=()=>{ if(!scrubbing) return; scrubbing=false; if(was&&V&&!V.playing) toggle(); was=false; scrub.blur(); };
    scrub.addEventListener('change',release); addEventListener('pointerup',release);
    const b=(label,title,fn)=>h('button',{type:'button',title,'aria-label':title,class:label==='‹'||label==='›'?'vstep':null,onclick:fn},label);
    const speed=h('select',{'aria-label':'Playback speed',title:'speed  (hold W = 2x, hold S = 0.5x)',onchange:e=>{ V.speed=+e.target.value; e.target.blur(); }},[0.25,0.5,1,2,4].map(s=>h('option',{value:s,selected:s===1},s+'×')));
    const loop=h('label',{class:'vloop',title:'play the clip again when it ends'},h('input',{type:'checkbox',checked:true,onchange:e=>{ V.noLoop=!e.target.checked; e.target.blur(); }}),'loop');
    playerEl=h('div',{class:'vplayer'},h('div',{class:'vscrubwrap'},scrub,ticks),
      h('div',{class:'vprow'},b('⏮','restart the clip  (Home)',()=>jump(V.clip[0])),b('−5 s','back 5 seconds  (←)',()=>rel(-5)),b('‹','one frame back  (Shift+←  or  ,)',()=>step(-1)),play,
        b('›','one frame forward  (Shift+→  or  .)',()=>step(1)),b('+5 s','forward 5 seconds  (→)',()=>rel(5)),speed,loop,time));
    playerEl._speed=speed; playerEl._scrub=scrub; playerEl._ticks=ticks; playerEl._time=time; playerEl._play=play; playerEl._rel=rel; playerEl._step=step; playerEl._jump=jump;
    return playerEl; }
  function paintPlayer(){ if(!playerEl||!V||!V.clip) return; const [c0,c1]=V.clip, len=Math.max(1,c1-c0);
    if(!scrubbing) playerEl._scrub.value=Math.round(Math.max(0,Math.min(1,(V.t-c0)/len))*1000);
    playerEl._time.textContent=Math.max(0,(V.t-c0)*V.bs).toFixed(1)+' / '+(len*V.bs).toFixed(1)+' s';
    playerEl._play.textContent=V.playing?'❚❚':'▶';
    const key=c0+'-'+c1+'-'+V.a+'-'+V.b; if(key!==tickKey){ tickKey=key;                      // marks where one of the two dies (purple = stabbed), so you can skip to the moment
      playerEl._ticks.replaceChildren(...(V.meta.events||[]).filter(e=>e.t==='death'&&e.b>=c0&&e.b<=c1&&(e.v===V.a||e.v===V.b)).map(e=>h('i',{class:e.stab?'stab':'',style:`left:${(e.b-c0)/len*100}%`,title:(e.stab?'stab':'death')+' · '+((e.b-c0)*V.bs).toFixed(1)+' s'}))); } }
  // the weapon each of the two has out (item name from /static/weapon_names.json, made by tools/weapon_names.py), written under the name in 2D and 3D
  let WN=null; fetch('/static/weapon_names.json').then(r=>r.json()).then(j=>{ WN=j; if(V) draw(); }).catch(()=>{ WN={}; });
  const WD=(c,i)=>{ if(!V.T.wd) return 0; const v=V.T.wd[Math.max(0,Math.min(V.n-1,Math.round(i)))*V.m+c]; return v>0?v:0; };
  function weaponName(c,i){ const d=WD(c,i); if(d) return (WN&&WN[d])||('item '+d); const s=STB(c,i); return s==null?null:(s&1?'Knife':s&2?'melee weapon':s&4?'gun / other':null); }
  function hudText(){ if(V.scrub) V.scrub.value=Math.round(V.t); const s=V.t*V.bs; const tt=$('#tt'); if(tt) tt.textContent=tm(s)+'.'+Math.floor((s%1)*10)+' / '+tm(V.n*V.bs); paintPlayer();
    const el=V.hud; if(!el) return; const A=V.meta.cols[V.a], B=V.b!=null?V.meta.cols[V.b]:null; const pa=pos(V.a,V.t), pb=B?pos(V.b,V.t):null;
    let t=`<b>${esc(A.name)}</b>`; if(!pa) t+=' <span style="opacity:.7">(dead)</span>'; const pm=me(V.t);
    if(pm&&pb){ const d=Math.hypot(pb.x-pm.x,pb.y-pm.y), brg=Math.atan2(pm.y-pb.y,pm.x-pb.x)*180/Math.PI, rear=Math.abs(((pb.yaw-brg+540)%360)-180);
      t+=` vs <b>${esc(B.name)}</b> · ${Math.round(d)} u · ${V.sim?'the scripted spy is':'is'} ${rear>=90?'<b style="color:#c4a7ff">behind him</b>':rear>=60?'at his side':'in front of him'}`; }

    if(V.sim) t+=` · <b style="color:${OPT_COL[V.sim.technique]}">trying: ${OPT_NAME[V.sim.technique]}</b> (he moves as recorded, he does not react)`;
    if(V.meta.extra&&(V.meta.extra.tokens||V.meta.extra.note)) t+=` · <b>${esc(V.meta.extra.note||'simulation')}</b>`;
    el.innerHTML=t;
    const ya=$('#youare'); if(ya){ if(pm&&pb){ const d=Math.hypot(pb.x-pm.x,pb.y-pm.y), brg=Math.atan2(pm.y-pb.y,pm.x-pb.x)*180/Math.PI, rear=Math.abs(((pb.yaw-brg+540)%360)-180); const ok=rear>90&&d<90;
      ya.innerHTML=`<b>${Math.round(d)} u</b> · <b${ok?' style="color:#7c3aed"':''}>${rear>=90?'behind him':rear>=60?'at his side':'in front of him'}</b>${ok?' <span class="okstab">★ stab position</span>':''}`; } else ya.textContent='–'; } }

  function drawTL(){ if(!V||!V.tl) return; const c=V.tl, ctx=c.getContext('2d'), d=devicePixelRatio||1, W=c.clientWidth, H=c.clientHeight; ctx.setTransform(d,0,0,d,0,0); ctx.clearRect(0,0,W,H);
    const dark=matchMedia('(prefers-color-scheme:dark)').matches; const ink=dark?'#e8eaee':'#16181d', line=dark?'#2b2f37':'#e3e6eb';
    const x=b=>b/(V.n-1)*W; ctx.fillStyle=line; ctx.fillRect(0,H-10,W,4);
    // alive spans of A
    ctx.fillStyle=dark?'#3a3f4a':'#cfd5de'; let s=-1; for(let i=0;i<=V.n;i+=2){ const al=i<V.n&&V.T.x[i*V.m+V.a]!==-32768; if(al&&s<0)s=i; if(!al&&s>=0){ ctx.fillRect(x(s),H-10,Math.max(1,x(i)-x(s)),4); s=-1; } }
    for(const [m,i] of visible()){ const cc=momentColor(m); ctx.fillStyle=cc; if(m.kind==='fight'){ ctx.globalAlpha=.6; ctx.fillRect(x(m.b),H-16,Math.max(2,x(m.e)-x(m.b)),4); ctx.globalAlpha=1; continue; } const hgt=m.kind==='stab'?22:m.kind==='chance'?16:12; ctx.fillRect(x(m.b)-1,H-12-hgt,i===V.mi?4:2,hgt); }
    if(V.sim){ ctx.fillStyle=OPT_COL[V.sim.technique]; ctx.fillRect(x(V.sim.s0),2,Math.max(2,x(V.sim.s0+V.sim.path.length)-x(V.sim.s0)),4); }
    ctx.fillStyle=ink; ctx.fillRect(x(V.t)-1,0,2,H); }

  // ------------------------------------------------------------------ details graphs
  const G=[ {id:'dist',name:'distance (u) — green band = knife reach',min:0,max:400,lines:[['d','#2457d6']],marks:[90]},
            {id:'rear',name:'your angle in his frame: 0° = he faces you, 180° = dead behind (stab > 90°)',min:0,max:180,lines:[['rear_a','#7c3aed']],marks:[90]},
            {id:'vr',name:'speed toward the other (u/s): you (blue) · him (red)',min:-350,max:350,lines:[['vr_a','#2f6fe0'],['vr_b','#d64545']],marks:[0]} ];
  function drawDetails(){ if(!V||!V.details) return; const dark=matchMedia('(prefers-color-scheme:dark)').matches; const line=dark?'#2b2f37':'#e3e6eb', mute=dark?'#98a2b3':'#667085', ink=dark?'#e8eaee':'#16181d';
    const win=Math.round(5/V.bs), c0=Math.round(V.t);
    for(const g of G){ const c=$('#g_'+g.id); if(!c) continue; const dd=devicePixelRatio||1; if(c.width!==c.clientWidth*dd){ c.width=c.clientWidth*dd; c.height=c.clientHeight*dd; } const ctx=c.getContext('2d'), W=c.clientWidth,H=c.clientHeight; ctx.setTransform(dd,0,0,dd,0,0); ctx.clearRect(0,0,W,H);
      if(!V.pair){ctx.fillStyle=mute;ctx.fillText('…',4,12);continue;}
      const y=v=>H-4-(Math.max(g.min,Math.min(g.max,v))-g.min)/(g.max-g.min)*(H-8); const x=i=>(i-(c0-win))/(2*win)*W;
      ctx.strokeStyle=line; ctx.lineWidth=1; for(const v of g.marks){ ctx.beginPath(); ctx.moveTo(0,y(v)); ctx.lineTo(W,y(v)); ctx.stroke(); }
      if(g.id==='dist'){ ctx.fillStyle='rgba(29,138,90,.10)'; ctx.fillRect(0,y(90),W,y(0)-y(90)); }
      if(g.id==='rear'){ ctx.fillStyle='rgba(124,58,237,.08)'; ctx.fillRect(0,y(180),W,y(90)-y(180)); }
      for(const [k,colr] of g.lines){ const a=V.pair[k]; if(!a) continue; ctx.strokeStyle=colr; ctx.lineWidth=1.5; ctx.beginPath(); let pen=false; for(let i=Math.max(0,c0-win);i<=Math.min(V.n-1,c0+win);i++){ const v=a[i]; if(v==null){pen=false;continue;} const xx=x(i),yy=y(v); if(!pen){ctx.moveTo(xx,yy);pen=true;} else ctx.lineTo(xx,yy); } ctx.stroke(); }
      ctx.strokeStyle=ink; ctx.beginPath(); ctx.moveTo(W/2,0); ctx.lineTo(W/2,H); ctx.stroke(); }
    keyStrip('keysA',V.a); keyStrip('keysB',V.b); }
  function keyStrip(id,col){ const c=$('#g_'+id); if(!c||col==null) return; const dd=devicePixelRatio||1; if(c.width!==c.clientWidth*dd){ c.width=c.clientWidth*dd; c.height=c.clientHeight*dd; } const dark=matchMedia('(prefers-color-scheme:dark)').matches; const ctx=c.getContext('2d'), W=c.clientWidth,H=c.clientHeight; ctx.setTransform(dd,0,0,dd,0,0); ctx.clearRect(0,0,W,H);
    const win=Math.round(5/V.bs), c0=Math.round(V.t), real=V.meta.cols[col].recorder; const kfK=real?'rkf':'kf', ksK=real?'rks':'ks';
    $('#lg_'+id).textContent=(id==='keysA'?'your':'his')+' keys ('+(real?'real':'decoded from movement')+'): top W (green) / S (brown), bottom D (blue) / A (purple)';
    const x=i=>(i-(c0-win))/(2*win)*W, w=W/(2*win)+.5;
    for(let i=Math.max(0,c0-win);i<=Math.min(V.n-1,c0+win);i++){ const f=I8(col,i,kfK), s=I8(col,i,ksK); if(!isNaN(f)&&f!==0){ ctx.fillStyle=f>0?'#1d8a5a':'#b7791f'; ctx.fillRect(x(i),2,w,H/2-4); }
      if(!isNaN(s)&&s!==0){ ctx.fillStyle=s>0?'#2457d6':'#8a4fd6'; ctx.fillRect(x(i),H/2+2,w,H/2-4); } if(real&&I8(col,i,'atk')===1){ ctx.fillStyle='#d64545'; ctx.fillRect(x(i),0,w,3); } }
    ctx.strokeStyle=dark?'#e8eaee':'#16181d'; ctx.beginPath(); ctx.moveTo(W/2,0); ctx.lineTo(W/2,H); ctx.stroke(); }

  return {twoPoints:(c,o,tf)=>twoPoints(c,o,tf), showPoints:()=>showPoints(), render, leave, overlays, reviewArrow, coachingArrow, recordedCoachingTrace, readScope, pos:(c,tf)=>pos(c,tf), simAt:tf=>simAt(tf), path:(c,tf,k,back)=>path(c,tf,k,back), moveOf:c=>moveOf(c), st:(c,tf)=>STB(c,tf), stateText:(c,tf)=>stateText(c,tf), strafe:(c,r,tf)=>strafe(c,r,tf), counterPath, matadorCue:(c,r,tf)=>matadorCue(c,r,tf), fast:on=>on?holdStart('mouse',2,false):holdEnd('mouse'), weaponName:(c,tf)=>weaponName(c,tf), dlevel:c=>dlevel(c), CLS2, OPT_COL, OPT_NAME, setMode3d:on=>setMode3d(on), get state(){return V;}, redraw:()=>draw()};
})();
