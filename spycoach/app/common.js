// shared helpers
const CLS = {1:'Scout',2:'Sniper',3:'Soldier',4:'Demoman',5:'Medic',6:'Heavy',7:'Pyro',8:'Spy',9:'Engineer'};
const CLS2 = {1:'Sc',2:'Sn',3:'So',4:'De',5:'Me',6:'He',7:'Py',8:'Sp',9:'En'};
const TEAM_COL = {2:'#d64545',3:'#2f6fe0'};
// ONE definition of the levels for every page, 2D and 3D: short tag (over his head), name, what it looks like, colour, THE stab for that level (circlestrafing/DIGEST.md)
const LV = {
  // counter = the stab for the level, just its name (UPDATE: no "stab that fits" explanations); how = the explanation (tooltip / glossary)
  '0':  {tag:'0',   name:'level 0/2', plain:'runs straight at you / backs off (W/S, no strafe)', move:'straight in / out', col:'#8f9bb3', counter:'matador', how:'one way, then the other; only W/S players can be matadored'},
  '1':  {tag:'1',   name:'level 1',   plain:'stays in front of you: strafes the same way you do', move:'with you', col:'#2f6fe0', counter:'circle strafe', how:'keep strafing one direction, wide circle, aim for his side and behind him'},
  '1i': {tag:'1i',  name:'1 inside',  plain:'level 1 who turns the strafe (short steps, turns at you)', move:'turning the strafe', col:'#0ea5b7', counter:'inside stab', how:'cut inside when he turns the strafe'},
  '3':  {tag:'3/?', name:'level 3/?', plain:'strafes between two points on his own rhythm (base level not known yet: 3 is a habit on top of 1 or 4)', move:'between two points', col:'#1d8a5a', counter:'level 3 stab', how:'run to his free point'},
  '3j': {tag:'3',   name:'level 3 juking', plain:'jukes between two points too fast to predict', move:'juking', col:'#7fcf9f', counter:'glue', how:'stay glued to his back while he jukes'},
  '3/1':{tag:'3/1', name:'level 3/1', plain:'jukes between two points but keeps you in front of him', move:'between two points', col:'#3aa07a', counter:'level 3 stab', how:'run to his free point'},
  '3/4':{tag:'3/4', name:'level 3/4', plain:'jukes, and goes around you once you get close', move:'between two points', col:'#b5652e', counter:'level 4 stab', how:'forwards, then backwards'},
  '4':  {tag:'4',   name:'level 4',   plain:'goes around you (same rotation as you), lets you pass', move:'around you', col:'#d64545', counter:'level 4 stab', how:'forwards, then backwards (backwards only on very consistent players)'},
  '4.1':{tag:'4.1', name:'level 4.1', plain:'goes around you, then backs off', move:'around, then back', col:'#e08a1e', counter:'glue', how:'stay glued to him as he backs off'},
  '4.2':{tag:'4.2', name:'level 4.2', plain:'goes around you and keeps widening the circle: moves out, never comes close, boxes you into his wide corner', move:'around, widening', col:'#c2367a', counter:'cut him off early', how:'let him take his wide corner, cut inside it (no backpedal)'},
  '4.3':{tag:'4.3', name:'level 4.3', plain:'cuts the inside of your curve: a tight, corner-like turn while you go wide (at real corners or in the open)', move:'cutting your corner', col:'#b8860b', counter:'.3 stab', how:'let him cut your corner, then forwards-backwards just past it, on its inside'},
  'still':{tag:'–', name:'standing', plain:'stands still (not a level)', move:'standing', col:'#b0b6c3', counter:null},
  'mixed':{tag:'?', name:'no clear level', plain:'half with you, half around you', move:'', col:'#ccd', counter:null},
};
LV['3/4.1/4.3'] = {...LV['4.3'], tag:'3/4.1/4.3', name:'level 3/4.1/4.3',
  plain:'jukes between two spots, goes around and backs off, and cuts corners'};
const lvFam = c => ({'1':'1','1i':'1','3/1':'1','4':'4','4.1':'4','4.2':'4','4.3':'4','3/4':'4','3/4.1/4.3':'4','0':'0','3':'3','3j':'3'})[c]||c;
// spy vs spy (CRD part 3 at 53:00, confirmed by top hat on Discord 2026-11-26): when he is going for the stab himself, levels 1 and 4 get the same answer
const SPY_VS_SPY = 'If he is a spy going for the stab: inside stab, whatever his level. Spot his long strafe, don\'t take it wider than him, run into him, let him almost reach your side so he turns for the stab, then the split-second backpedal. It\'s about where he looks, not who gets further back.';
const spyVsSpyLine = () => h('div',{class:'legend',style:'margin:4px 0 6px;border-left:3px solid #0ea5b7;padding-left:8px'}, SPY_VS_SPY);
// the label of a profile ('3/1', '1 inside', '4/4.1 + 1') -> the level code whose stab applies (same rule as cstrafe/levels.py counter_code)
function counterCode(label){ if(!label) return null; const base=label.split(' + ')[0].trim(); if(base.split('/').includes('4.3')) return '4.3'; if(base==='1 inside'||base.endsWith('/1 inside')) return '1i';
  if(base.startsWith('3/')) return ({'1':'3','4':'4','4/4.1':'4.1','4.1':'4.1','4.2':'4.2','0':'3'})[base.slice(2)]||'3'; if(base==='4/4.1') return '4.1'; return LV[base]?base:null; }
function labelChip(label){ if(label&&label.includes(' + ')){ const parts=label.split(' + ').map(x=>'level '+x.trim().replace(/^4\/4\.1$/,'4').replace(/ inside/,' (turns the strafe)')); return h('span',{class:'lvchip',style:'--c:#8a8fa0;font-size:14px;padding:1px 10px',title:'spy v spy: moves like '+parts.join(' and ')+' (going for the stab looks like level 4)'},'multiple'); }
  const c=counterCode(label)||(label||'').split(' + ')[0]; return h('span',{class:'lvchip',style:`--c:${(LV[c]||{}).col||'#999'};font-size:14px;padding:1px 10px`,title:(LV[c]||{}).plain||''}, label?('level '+label.replace(/^1 inside$/,'1 inside')):'no level yet'); }
const lvName = c => (LV[c]||{}).name || (c?('level '+c):'?');
const lvCol = c => (LV[c]||{}).col || '#999';
// THE way a player's verdict is written everywhere (server.verdict): 'level 4', 'level 4 ?' (unsure), 'switches: level 1 / level 4'
const UNSURE_TIP = 'unsure: few encounters or fights so far';
const lvLabel = v => !v ? 'no level yet' : v.code==='multiple' ? 'multiple' : lvName(v.code)+(v.sure?'':' ?');          // the overview never shows '3/1 + 4' (UPDATE)
const lvSwitches = v => (v&&v.alt&&v.alt.length) ? 'spy v spy: moves like '+v.alt.map(lvName).join(' and ') : 'spy v spy: moves like several levels';   // two levels only happen in spy v spy (D26)
const lvVerdictChip = v => !v ? null : h('span',{class:'lvchip',style:`--c:${v.code==='multiple'?'#8a8fa0':lvCol(v.code)};flex:none`,title:v.code==='multiple'?lvSwitches(v):((LV[v.code]||{}).plain||'')+(v.sure?'':' · '+UNSURE_TIP)}, lvLabel(v));
const lvChip = (c, extra) => h('span',{class:'lvchip',style:`--c:${(LV[c]||{}).col||'#999'}`,title:(LV[c]||{}).plain||''}, lvName(c)+(extra||''));
// moment kinds: the things you skip to (viewer list, timeline, player page)
const MK = {
  normal:  {label:'normal stab', col:'#7c3aed', test:m=>m.kind==='stab'&&m.tags.includes('normal')},
  trick:   {label:'trickstab',   col:'#d946ef', test:m=>m.kind==='stab'&&m.tags.includes('trick')},
  swing:   {label:'missed swings', col:'#9ca3af', test:m=>m.kind==='swing'},
  stabbed: {label:'got stabbed', col:'#ef4444', test:m=>m.kind==='stabbed'},
  died:    {label:'other deaths', col:'#f4a3a3', test:m=>m.kind==='died'},
  fight:   {label:'fights', col:'#10b981', test:m=>m.kind==='fight'},
};
function momentColor(m){ if(m.kind==='stab') return m.tags.includes('trick')?MK.trick.col:MK.normal.col; if(m.kind==='chance') return '#f59e0b'; if(m.kind==='swing') return MK.swing.col; if(m.kind==='stabbed') return MK.stabbed.col; if(m.kind==='died') return MK.died.col; if(m.kind==='fight') return MK.fight.col; return '#999'; }
const TECHN = {circle:'circle strafe', matador:'matador', glue:'glue stab', backpedal:'backpedal stab', inside:'inside stab'};
function momentText(m){
  const vs = m.vs_name ? `${m.vs_name}${m.vs_cls?' ('+(CLS[m.vs_cls]||'')+')':''}` : '';
  const lv = m.lvl&&LV[m.lvl]&&!['still','mixed'].includes(m.lvl) ? ' · moved like '+lvName(m.lvl) : '';
  if(m.kind==='stab') return `${m.tags.includes('trick')?'Trickstab':'Normal stab'} on ${vs}${lv}`;
  if(m.kind==='swing') return `${m.tags.includes('hit')?'Hit, no stab':'Missed swing'} at ${vs}${lv}`;
  if(m.kind==='stabbed') return `Stabbed by ${vs}`;
  if(m.kind==='died') return `Died${vs?' to '+vs:''}${m.w?' ('+m.w+')':''}`;
  if(m.kind==='fight') return `Fight vs ${vs}${m.tags[0]&&LV[m.tags[0]]?' · moved like '+lvName(m.tags[0]):''}${m.outcome==='won'?' · won':m.outcome==='lost'?' · lost':''}`;
  return m.kind;
}
const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => [...r.querySelectorAll(s)];
function h(tag, attrs={}, ...kids){
  const e = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs||{})){
    if (k==='class') e.className=v; else if (k==='html') e.innerHTML=v; else if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (v!==false && v!=null) e.setAttribute(k,v===true?'':v);
  }
  for (const k of kids.flat()) if (k!=null && k!==false) e.append(k.nodeType?k:document.createTextNode(k));
  return e;
}
const cache = {};
async function api(path, opts){
  if (!opts && cache[path]) return cache[path];
  const r = await fetch('/api/'+path, opts);
  if (!r.ok) throw new Error(path+': '+r.status);
  const j = await r.json();
  if (!opts) cache[path]=j;
  return j;
}
const fmt = (v, d=1) => v==null||!isFinite(v) ? '–' : (+v).toFixed(d);
const pc = (v, d=1) => v==null||!isFinite(v) ? '–' : (100*v).toFixed(d)+'%';
function status(t){ $('#status').textContent = t||''; }
function esc(s){ return String(s).replace(/[&<>"]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
function go(hash){ location.hash = hash; }
function openViewer(stem, o={}){
  const q = new URLSearchParams(); for (const k of ['a','vs','at','fs','k','m','cam','b','t']) if (o[k]!=null) q.set(k,o[k]);
  go('#/viewer/'+encodeURIComponent(stem)+(q.toString()?'?'+q:''));
}
function barRow(label, v, lo, hi, n, max){
  const w = v==null?0:Math.min(100, 100*v/max);
  const ci = (lo!=null&&hi!=null) ? h('i',{style:`position:absolute;left:${Math.min(100,100*lo/max)}%;width:${Math.max(.5,Math.min(100,100*hi/max)-Math.min(100,100*lo/max))}%;top:3px;bottom:3px;background:rgba(0,0,0,.35);border-radius:2px`}) : null;
  return h('div',{class:'row',style:'margin:2px 0'}, h('div',{style:'width:290px;font-size:12px'},label), h('div',{class:'bar grow'},h('i',{style:`width:${w}%`}),ci), h('div',{class:'mono',style:'width:130px;text-align:right'}, v==null?'–':pc(v)+(lo!=null?`  (${pc(lo,0)}–${pc(hi,0)})`:''), h('span',{class:'mute'},'  n='+n)));
}

// ---- terminology woven into the analysis: every tutorial term (or our defined term) in rendered text gets a hover definition and links to the glossary
let GLOS = null;
fetch('/static/glossary.json').then(r=>r.json()).then(g=>{ GLOS={}; for(const e of g) GLOS[e.id]=e; }).catch(()=>{});
const TERM_ALIASES = [['1 inside','level-1-inside'],['trickstab','trickstab'],['normal stab','trickstab'],['circle strafe','circle-strafe'],['circle-strafe','circle-strafe'],['matador','matador'],['glue stab','glue'],['glue','glue'],['backpedal stab','backpedal'],['inside stab','inside-stab'],['turning the strafe','turn-the-strafe'],['turn the strafe','turn-the-strafe'],['slalom','slalom'],['adjusting','adjusting'],['crossing over','crossing-over'],['outstrafing','outstrafing'],['level 4.1','level-4-1'],['level 0','level-0'],['level 1','level-1'],['level 3','level-3'],['level 4','level-4'],['juking','level-3'],['level 3/1','level-3-1'],['level 3/4','level-3-4'],['level 4 stab','level-4-stab'],['level 3 stab','level-3-stab'],['fight','fight']].sort((a,b)=>b[0].length-a[0].length);
const TERM_RE = new RegExp('\\b('+TERM_ALIASES.map(a=>a[0].replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')+')\\b','gi');
function termify(root){
  if(!GLOS){ setTimeout(()=>termify(root),400); return; }
  const walker=document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {acceptNode:n=>{ const p=n.parentElement; if(!p||p.closest('.term,a,button,select,option,input,script,style,canvas,textarea,th')) return NodeFilter.FILTER_REJECT; TERM_RE.lastIndex=0; return TERM_RE.test(n.nodeValue)?NodeFilter.FILTER_ACCEPT:NodeFilter.FILTER_REJECT; }});
  const nodes=[]; while(walker.nextNode()) nodes.push(walker.currentNode);
  for(const n of nodes){ TERM_RE.lastIndex=0; const frag=document.createDocumentFragment(); let last=0, m; const t=n.nodeValue;
    while((m=TERM_RE.exec(t))){ const id=(TERM_ALIASES.find(a=>a[0]===m[1].toLowerCase())||[])[1]; const e=GLOS[id]; frag.append(document.createTextNode(t.slice(last,m.index)));
      const sp=document.createElement(e?'a':'span'); sp.className='term'; sp.textContent=m[1]; if(e){ sp.href='#/glossary/'+id; sp.title=e.def.split('. ')[0]+'.  ['+(e.src==='tutorial'?'tutorial part '+e.part:e.src==='discord'?'community definition':'our term')+']'; } frag.append(sp); last=m.index+m[1].length; }
    frag.append(document.createTextNode(t.slice(last))); n.parentNode.replaceChild(frag,n); }
}

// ---- feedback: flag any level reading ("no, that's 1" / "can't tell"). ctx = {stem, a, vs, b, kind, shown}. Stored on the server (feedback.jsonl), listed at #/feedback.
const FB_SAYS = [['right','✓ right'],['wrong','✗ wrong (level not given)'],['3','juking (3)'],['0','0/2'],['1','1'],['1i','1 inside'],['3/1','3/1'],['3/4','3/4'],['4','4'],['4.1','4.1'],['4.2','4.2'],['4.3','4.3'],['cant_tell',"can't tell"],['not_a_fight','not a fight']];
function flagBtn(ctx){
  const b=h('button',{class:'flagbtn',title:'is this reading wrong? tell us what it was',onclick:e=>{ e.stopPropagation(); e.preventDefault(); openFlag(b, ctx); }},'⚑');
  return b; }
function openFlag(anchor, ctx){
  $$('.flagpop').forEach(x=>x.remove());
  let says=null; const note=h('input',{placeholder:'note (optional): what made you think so',maxlength:500,style:'width:100%;margin-top:6px'});
  const msg=h('div',{class:'legend',style:'margin-top:4px'});
  const chips=h('div',{class:'chips',style:'margin-top:4px'}, FB_SAYS.filter(([k])=>k!=='wrong').map(([k,l])=>{ const c=h('button',{class:'chip2',style:`--c:${k==='right'?'#1d8a5a':(LV[k]||{}).col||'#8a8fa0'}`,onclick:e=>{ e.stopPropagation(); says=k; $$('.chip2',chips).forEach(x=>x.classList.remove('on')); c.classList.add('on'); }}, l); return c; }));
  const send=h('button',{class:'pri',style:'margin-top:6px',onclick:async e=>{ e.stopPropagation(); if(!says){ msg.textContent='pick what it was first'; return; }
    try{ const r=await fetch('/api/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.assign({},ctx,{says,note:note.value}))}).then(r=>r.json());
      if(r.ok){ pop.innerHTML=''; pop.append(h('div',{},'Thanks — saved. ',h('a',{href:'#/feedback'},'all feedback →'))); anchor.classList.add('flagged'); setTimeout(()=>pop.remove(),2500); } else msg.textContent=r.error||'could not save'; }
    catch(err){ msg.textContent='could not save: '+err.message; } }},'send');
  const pop=h('div',{class:'flagpop',onclick:e=>e.stopPropagation()}, h('div',{style:'font-weight:600'},`The app says: ${ctx.shown?(LV[ctx.shown]?lvName(ctx.shown):ctx.shown):'—'}. What was it really?`), chips, note, h('div',{class:'row'}, send, h('button',{onclick:e=>{ e.stopPropagation(); pop.remove(); }},'cancel')), msg);
  document.body.append(pop); const r=anchor.getBoundingClientRect(); pop.style.left=Math.min(innerWidth-340, Math.max(8, r.left-150))+'px'; pop.style.top=Math.min(innerHeight-230, r.bottom+6)+'px';
  setTimeout(()=>addEventListener('click', function off(ev){ if(!pop.contains(ev.target)){ pop.remove(); removeEventListener('click', off); } }), 0); }

// ---- viewer preferences: one place, shared by Swipe, the 2D viewer and the 3D viewer (localStorage; other windows / the Swipe iframe are told through the 'storage' event)
// subject = the player being read (his level is the question), opponent = the one he is fighting. Very different from the team colours on purpose.
const VIEW_DEFAULTS = {highlight:true, subject:'#ff2fd0', opponent:'#22d3ee', hitbox:false, models:true, map:true, viewmodel:true, names:true, cam:'orbit', mode:'3d'};
const VIEW_KEY = 'spycoach.view';
function viewPrefs(){ let s={}; try{ s=JSON.parse(localStorage.getItem(VIEW_KEY)||'{}')||{}; }catch(_){} const p={...VIEW_DEFAULTS}; for(const k in VIEW_DEFAULTS){ if(typeof s[k]===typeof VIEW_DEFAULTS[k]) p[k]=s[k]; }
  for(const k of ['subject','opponent']) if(!/^#[0-9a-f]{6}$/i.test(p[k])) p[k]=VIEW_DEFAULTS[k]; return p; }
function setViewPref(patch){ const p={...viewPrefs(),...patch}; try{ localStorage.setItem(VIEW_KEY,JSON.stringify(p)); }catch(_){} return p; }
// the colour a player is drawn in: subject / opponent colour while highlighting is on, else his team colour
function roleColor(i, subject, opponent, team){ const p=viewPrefs(); if(p.highlight){ if(i===subject) return p.subject; if(i===opponent) return p.opponent; } return TEAM_COL[team]||'#888'; }

// ---- people: Discord picture (or an initial), badges
function avatarEl(person, size=32){ const px=size+'px';
  if(person&&person.avatar){ const img=h('img',{class:'avatar',src:person.avatar,alt:'',width:size,height:size,loading:'lazy',referrerpolicy:'no-referrer',style:`width:${px};height:${px}`}); img.onerror=()=>img.replaceWith(avatarEl({name:person.name},size)); return img; }
  return h('span',{class:'avatar initial',style:`width:${px};height:${px};font-size:${Math.round(size*.45)}px`},((person&&person.name)||'?').slice(0,1).toUpperCase()); }
// badge: {label, icon (emoji), image (emoticon file), color}
function badgeEl(b, big){ const face=b.image?h('img',{src:'/emoticons/'+encodeURIComponent(b.image),alt:'',width:big?26:18,height:big?26:18}):h('span',{class:'bicon'},b.icon||'⭐');
  return h('span',{class:'badge'+(big?' big':''),title:b.label,style:b.color?`--bc:${b.color}`:''},face,big?h('b',{},b.label):null); }
