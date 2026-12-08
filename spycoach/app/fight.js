// "Fight the bot": where to play against the Spy bot, and a live look into its head.
const Fight = (() => {
  const CLASS = CLS, MOVE = ['stand','toward you','left+in','left','left+out','away','right+out','right','right+in'];
  const SET = [['Neural net','Level thinker'],['Stock knife','Kunai'],['Normal health','Spy duel health'],['No lures','Lures on'],['Relaxed','Normal','Sharp'],['Knife only','Gun + Dead Ringer']];
  const PLAN = ['circle (left)','circle (right)','matador (left)','matador (right)','backpedal (left)','backpedal (right)','glue'];
  const EV = [['0','0'],['1','1'],['1i','1i'],['4','4'],['4.1','4.1'],['3','3']];
  const GROUP = [['you: 4 glimpses',0,16],['its own path',16,24],['speed',24,26],['view, knife, health',26,29],['your class',29,33],['walls around',33,41],['range, delay',41,43],['the others',43,61],['kunai, crowd',61,63]];
  // The Spy duel network (net 2) has its own inputs.
  const GROUP_SPY = [['you: 4 glimpses',0,16],['its own path',16,24],['speed',24,26],['view, knife',26,28],['walls around',28,36],['range, delay',36,38],['you lately (1.5 s)',38,44],['you lately (6 s)',44,50],['how long already',50,51]];
  const PHASE = {roam:'looking for someone',search:'going where it last saw you',trained:'the network moves it',swing:'stab!',health:'getting a health pack',alert:'turning to whoever shot it',retreat:'backing off',bait_fake_run:'pretending to run',bait_corner:'waiting behind a corner',bait_gun:'poking with the revolver',gun:'shooting',route:'going around to you',juke:'zigzagging in',ringer:'Dead Ringer out, waiting to be shot',feign:'playing dead',feign_health:'playing dead, getting health',circle:'circling',matador:'matador',backpedal:'backpedalling',glue:'sticking to the back',climb:'finding the way up or down to you'};
  let root, es, raf, cur, net, sample, sampleAt=0, trail=[], glow={}, port, live=false, info={servers:[]}, poll, ids, seenEvent=0;

  const color = v => { const a=Math.min(1,Math.abs(v)); return v>=0?`rgba(151,223,204,${.12+.88*a})`:`rgba(255,150,96,${.12+.88*a})`; };

  function leave(){ es&&es.close(); es=null; cancelAnimationFrame(raf); clearInterval(poll); raf=0; }

  async function refresh(){
    try{ info = await api('fight',{}); }catch(e){ info={servers:[]}; }
    if(!root) return;
    const hub=info.servers.find(s=>s.mode===1), duels=info.servers.filter(s=>s.mode===2), busy=duels.filter(s=>s.people);
    const online=info.servers.reduce((a,s)=>a+s.people,0), el=$('#ft-join');
    const kids=[];
    if(info.public&&hub&&hub.address){
      kids.push(h('a',{class:'ft-go',href:'steam://connect/'+hub.address},'Play now'),
        h('button',{onclick:e=>{navigator.clipboard.writeText('connect '+hub.address);e.target.textContent='Copied';}},'connect '+hub.address));
    } else kids.push(h('span',{class:'mute'},hub?'The server is running, but not open to the public yet.':'The server is offline right now.'));
    kids.push(h('span',{class:'mute'},online===1?'1 person fighting it':online+' people fighting it',duels.length?` · ${duels.length-busy.length} of ${duels.length} private 1v1s free`:''));
    el.replaceChildren(...kids);
    const pick=[hub,...busy].filter(Boolean);
    $('#ft-pick').replaceChildren(...(pick.length>1?pick.map((s,i)=>h('button',{class:s.port===port?'on':'',onclick:()=>watch(s.port)},s.mode===1?'Shared arena':'1v1 #'+i)):[]));
    const best=(hub&&hub.people?hub:busy[0]);
    if(best&&!port) watch(best.port);
  }

  function watch(p){
    es&&es.close(); port=p; trail=[]; live=false;
    es=new EventSource('/api/fight/stream/'+p);
    es.onmessage=e=>{ live=true; take(JSON.parse(e.data)); };
    es.addEventListener('idle',()=>{ live=false; });
    es.onerror=()=>{ live=false; };
  }
  

  function take(d){
    if(cur&&cur.map!==d.map) trail=[];
    cur=d;
    if(d.bot){
      const last=trail[trail.length-1];
      if(last&&Math.hypot(last[0]-d.bot[0],last[1]-d.bot[1])>400) trail=[];
      trail.push([d.bot[0],d.bot[1]]); if(trail.length>40) trail.shift();
    }
    text(d);
  }

  function text(d){
    const csc=d.set&&d.set[0]===1;
    $('#ft-live').textContent=live?'LIVE':'RECORDING';
    $('#ft-live').classList.toggle('on',live);
    $('#ft-set').textContent=(d.set||[]).map((v,i)=>SET[i]&&SET[i][v]).filter(Boolean).join(' · ');
    $('#ft-score').textContent=`Claude ${d.score[0]} : ${d.score[1]} players`;
    const who=d.target&&d.p.find(p=>p[0]===d.target);
    $('#ft-phase').textContent=!d.bot?'It is dead. Back in a second.':(who?`Going for the ${CLASS[who[1]]||'player'}: `:'')+(PHASE[d.phase]||d.phase||'');
    $('#ft-net').hidden=csc; $('#ft-csc').hidden=!csc;
    if(csc) levels(d); else decision(d);
    const log=$('#ft-log'); for(const [id,t] of d.events||[]){ if(id>seenEvent||id<seenEvent-50){ seenEvent=id; log.prepend(h('div',{},t)); while(log.children.length>6) log.lastChild.remove(); } }
  }

  const bar=(label,v,col,note)=>h('div',{class:'ft-bar'},h('span',{},label),h('div',{class:'bar'},h('i',{style:`width:${Math.max(0,Math.min(100,v*100))}%;background:${col||'var(--accent)'}`})),h('b',{},note??Math.round(v*100)+' %'));

  function levels(d){
    const box=$('#ft-csc');
    if(!d.ev){ box.replaceChildren(h('div',{class:'mute'},'Nobody in its sight.')); return; }
    const L=LV[d.level], top=Math.max(50,...d.ev);
    box.replaceChildren(
      h('div',{class:'ft-think'},'It thinks you are ',h('b',{style:`color:${L?L.col:'inherit'}`},L?L.name:'… not sure yet'),L?h('div',{class:'mute'},L.plain):null),
      h('h3',{},'What it saw you do'), ...EV.map(([k],i)=>bar(LV[k].name,d.ev[i]/top,LV[k].col,(d.ev[i]/100).toFixed(1))),
      h('h3',{},'What it wants to do'), h('div',{class:'ft-think'},h('b',{},d.plan),d.eta<8?` in ${d.eta.toFixed(1)} s`:' (no stab in sight)'),
      bar('thinks it works',d.conf), h('h3',{},'How far it still trusts each stab against you'),
      ...d.trust.map((v,i)=>i%2===0||i===6?bar(PLAN[i].replace(' (left)',''),v/100,'#8fb4ff'):'').filter(Boolean));
  }

  function decision(d){
    const s=d.net!==undefined;
    $('#ft-stab').replaceChildren(bar('stab now?',s?d.stab:0,s&&d.stab>.5?'#ff9660':'#97dfce'));
    $('#ft-move').textContent=s?'moves: '+MOVE[d.move]:'Too far away: the network takes over within about 8 metres.';
  }

  function fit(c){ const r=c.getBoundingClientRect(), k=devicePixelRatio||1; if(c.width!==Math.round(r.width*k)||c.height!==Math.round(r.height*k)){ c.width=Math.round(r.width*k); c.height=Math.round(r.height*k); } const x=c.getContext('2d'); x.setTransform(k,0,0,k,0,0); x.clearRect(0,0,r.width,r.height); return [x,r.width,r.height]; }

  function drawMap(){
    const [x,W,H]=fit($('#ft-map')); if(!cur) return;
    const bot=cur.bot||(trail.length?[...trail[trail.length-1],0,0,0]:cur.p[0]&&[cur.p[0][2],cur.p[0][3],0,0,0]); if(!bot) return;
    const near=cur.p.filter(p=>Math.hypot(p[2]-bot[0],p[3]-bot[1])<1600), far=Math.max(220,...near.map(p=>Math.hypot(p[2]-bot[0],p[3]-bot[1])+60));
    drawMap.z=drawMap.z?drawMap.z+(far-drawMap.z)*.06:far;
    const z=Math.min(W,H)/2/drawMap.z, X=v=>W/2+(v-bot[0])*z, Y=v=>H/2-(v-bot[1])*z;
    x.strokeStyle='rgba(160,185,215,.10)'; x.lineWidth=1;
    for(let g=Math.floor((bot[0]-drawMap.z*2)/128)*128; g<bot[0]+drawMap.z*2; g+=128){ x.beginPath(); x.moveTo(X(g),0); x.lineTo(X(g),H); x.stroke(); }
    for(let g=Math.floor((bot[1]-drawMap.z*2)/128)*128; g<bot[1]+drawMap.z*2; g+=128){ x.beginPath(); x.moveTo(0,Y(g)); x.lineTo(W,Y(g)); x.stroke(); }
    trail.forEach((p,i)=>{ if(!i) return; x.strokeStyle=`rgba(255,120,90,${i/trail.length*.8})`; x.lineWidth=2.5; x.beginPath(); x.moveTo(X(trail[i-1][0]),Y(trail[i-1][1])); x.lineTo(X(p[0]),Y(p[1])); x.stroke(); });
    const body=(px,py,yaw,col,r,wedge)=>{
      const a=-yaw*Math.PI/180;
      if(wedge){ x.fillStyle='rgba(255,150,96,.16)'; x.beginPath(); x.moveTo(X(px),Y(py)); x.arc(X(px),Y(py),Math.max(20,85*z),a+Math.PI/2,a+Math.PI*1.5); x.fill(); }
      x.fillStyle=col; x.beginPath(); x.arc(X(px),Y(py),r,0,7); x.fill();
      x.strokeStyle=col; x.lineWidth=2.5; x.beginPath(); x.moveTo(X(px),Y(py)); x.lineTo(X(px)+Math.cos(a)*r*2.2,Y(py)+Math.sin(a)*r*2.2); x.stroke();
    };
    const r=Math.max(7,Math.min(20,24*z));
    for(const p of cur.p){ body(p[2],p[3],p[5],p[0]===cur.target?'#8fb4ff':'#5a7bb8',r,p[0]===cur.target); x.fillStyle='#dfe9f7'; x.font='12px Barlow,sans-serif'; x.textAlign='center'; x.fillText((CLASS[p[1]]||'')+' '+p[6],X(p[2]),Y(p[3])-r-8); }
    if(cur.bot) body(cur.bot[0],cur.bot[1],cur.bot[3],'#ff785a',r,false), x.fillText('Claude '+cur.bot[4],X(bot[0]),Y(bot[1])-r-8);
  }

  function drawNet(){
    const c=$('#ft-brain'); if(!c||$('#ft-net').hidden) return;
    const [x,W,H]=fit(c); if(!net||!cur) return;
    const which=cur.net||0, N=net[which]; if(!N) return;
    const on=cur.net!==undefined, vals=[on?cur.x.map(v=>v/50):[],on?cur.a.map(v=>v/100):[],on?cur.b.map(v=>v/100):[],on?cur.y.map((v,i)=>i===cur.move?1:(i===9?cur.stab*2-1:Math.tanh(v/50/4))):[]];
    const n=[N.inputs,64,64,10], col=[W<420?84:112,0,0,W-74]; col[1]=col[0]+(col[3]-col[0])*.36; col[2]=col[0]+(col[3]-col[0])*.7; const pos=[];
    for(let l=0;l<4;l++){ pos[l]=[]; for(let i=0;i<n[l];i++) pos[l].push([col[l],14+(H-28)*(n[l]===1?.5:i/(n[l]-1))]); }
    // Ease toward the newest values, so ten updates a second look alive.
    for(let l=0;l<4;l++){ const g=glow[l]=glow[l]&&glow[l].length===n[l]?glow[l]:new Array(n[l]).fill(0); for(let i=0;i<n[l];i++) g[i]+=((vals[l][i]||0)-g[i])*.22; }
    for(let l=0;l<3;l++) for(const [to,from,w] of N.edges[l]){ const s=glow[l][from]*w; const a=Math.min(.75,Math.abs(s)*.5); if(a<.03) continue; x.strokeStyle=s>0?`rgba(151,223,204,${a})`:`rgba(255,150,96,${a})`; x.lineWidth=.6+a*1.6; x.beginPath(); x.moveTo(...pos[l][from]); x.lineTo(...pos[l+1][to]); x.stroke(); }
    for(let l=0;l<4;l++) for(let i=0;i<n[l];i++){ const v=glow[l][i], big=l===3?7:3+Math.min(2,Math.abs(v)*2); x.fillStyle=color(v); x.beginPath(); x.arc(pos[l][i][0],pos[l][i][1],big,0,7); x.fill(); }
    x.font='10px Barlow,sans-serif'; x.fillStyle='rgba(190,208,230,.75)'; x.textAlign='right';
    for(const [t,a,b] of which===2?GROUP_SPY:GROUP) if(a<n[0]) x.fillText(t,col[0]-9,(pos[0][a][1]+pos[0][Math.min(b,n[0])-1][1])/2+3);
    x.textAlign='left'; pos[3].forEach((p,i)=>{ x.fillStyle=on&&(i===cur.move||(i===9&&cur.stab>.5))?'#fff':'rgba(190,208,230,.6)'; x.fillText(i===9?'STAB':MOVE[i],p[0]+11,p[1]+3); });
  }

  function frame(t){
    raf=requestAnimationFrame(frame);
    if(!live&&sample&&t-sampleAt>100&&!document.hidden){ sampleAt=t; take(sample[Math.floor(t/100)%sample.length]); }
    drawMap(); drawNet();
  }

  async function render(el){
    leave(); root=el; port=null; live=false; cur=null; trail=[]; seenEvent=0;
    el.replaceChildren(h('div',{class:'ft'},
      h('div',{class:'ft-hero'},h('div',{},h('h1',{},'Play against Claude!'),
        h('p',{},'Claude plays Spy in Team Fortress 2 now, and only wants one thing: your back. It learned to stab from how real players move. Join, pick any class, and see how long you last.'),
        h('div',{id:'ft-join',class:'row'})),
        h('ul',{},h('li',{},h('b',{},'Shared arena.'),' Everyone against Claude on Harvest. Vote to change its settings.'),
          h('li',{},h('b',{},'Private 1v1.'),' Claude for yourself on Badlands. Type !1v1 in the arena.'),
          h('li',{},h('b',{},'A brain for Spy duels.'),' Knife against knife it uses a second neural net, which practised against itself and copies of players from here.'),
          h('li',{},h('b',{},'You train the next Claude.'),' Fights are recorded: your Steam ID, player name, movement, class and hits. No chat.'))),
      h('div',{class:'row ft-top'},h('span',{id:'ft-live',class:'ft-badge'},'…'),h('b',{id:'ft-phase'}),h('span',{class:'right mute',id:'ft-score'})),
      h('div',{class:'row'},h('span',{id:'ft-pick',class:'seg'}),h('span',{class:'mute',id:'ft-set'})),
      h('div',{class:'ft-grid'},
        h('div',{class:'card'},h('h3',{},'From above'),h('canvas',{id:'ft-map'}),h('div',{class:'legend'},'Red: Claude and its path. Blue: players. Orange area: the back it wants to reach.'),h('div',{id:'ft-log',class:'legend'})),
        h('div',{class:'card'},h('h3',{},'Inside its head'),
          h('div',{id:'ft-net'},h('canvas',{id:'ft-brain'}),h('div',{class:'legend'},'Every dot is one real neuron of the network, at its value right now (green: positive, orange: negative). Only the three strongest connections into each neuron are drawn.'),h('div',{id:'ft-stab'}),h('div',{class:'mute',id:'ft-move'})),
          h('div',{id:'ft-csc',hidden:true})))));
    if(!net) try{ net=await (await fetch('/static/fight_net.json')).json(); }catch(e){ net=null; }   // the exported net is data ($TF2SPY_DATA/site), may be absent
    if(!sample) try{ sample=await (await fetch('/static/fight_sample.json')).json(); }catch(e){ sample=null; }
    await refresh(); poll=setInterval(refresh,10000); raf=requestAnimationFrame(frame);
  }

  // The banner on the other pages, only while the server is really open to the public.
  async function banner(){
    if(new URLSearchParams(location.search).get('embed')==='1') return;
    try{ const s=await api('fight',{}), el=$('#fightad'); document.body.classList.toggle('fight-open',!!s.public); if(!s.public) return; const n=s.servers.reduce((a,x)=>a+x.people,0);
      el.textContent='Play against Claude, live in TF2! '+(n?n+(n===1?' person is':' people are')+' in there right now. ':'')+'Join or watch it think →'; el.hidden=false; }catch(e){}
  }
  banner();
  return {render, leave};
})();
