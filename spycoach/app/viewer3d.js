// 3D view of a demo: ground from the BSP (no textures), real TF2 class models, hitboxes, ego camera at the watched player's eye or free orbit, an arm + knife/kunai view model.
// Everything that carries meaning is SHARED with the 2D map (viewer.js): the same toggles (arrows / what you could do / names), the same arrows (each player's recorded next second,
// coloured by what he is doing), the same option arrows and the same simulated technique. When a technique is tried in ego view, the camera is the simulated spy's eyes.
import * as THREE from 'three';
import { OrbitControls } from '/jslib/OrbitControls.js';

const CLASS_FILE = {1:'scout',2:'sniper',3:'soldier',4:'demo',5:'medic',6:'heavy',7:'pyro',8:'spy',9:'engineer'};
const EYE = {1:65,2:75,3:68,4:68,5:75,6:75,7:68,8:75,9:68};
const TEAM = {2:0xb8383b, 3:0x4f7fb5};
const hexc = s => new THREE.Color(s);

const st = { last:{}, mapOk:false, mapState:'loading map…', nvis:0, ready:false, active:false, mapName:null, geoms:{}, meshes:{}, opts:{map:true,models:true,hitbox:false,viewmodel:true}, cam:'ego', egoOf:'a', weapon:'knife', hfov:100, vmfov:90, arrowKey:'' };
let vmScene, vmCam, renderer, scene, camera, controls, root, canvas, labels, hud, viewmodel, mapObj, playerGroup, arrowGroup, ghostObj, hitGroup;
let V = null;

async function loadBin(path){
  const buf = await (await fetch(path)).arrayBuffer(); const dv = new DataView(buf); const hl = dv.getUint32(0,true);
  return {head: JSON.parse(new TextDecoder().decode(new Uint8Array(buf,4,hl))), buf, off: 4+hl};
}
async function modelData(name){
  if (st.geoms[name]) return st.geoms[name];
  const {head, buf, off} = await loadBin('/assets/models/'+name+'.bin');
  const nv = head.nv, nt = head.nt;
  const pos = new Float32Array(buf.slice(off, off+nv*12)), nrm = new Float32Array(buf.slice(off+nv*12, off+nv*24)), idx = new Uint32Array(buf.slice(off+nv*24, off+nv*24+nt*12));
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos,3)); g.setAttribute('normal', new THREE.BufferAttribute(nrm,3)); g.setIndex(new THREE.BufferAttribute(idx,1));
  if (head.skin){ const o2 = off+nv*24+nt*12; const si = new Uint8Array(buf.slice(o2, o2+nv*4)), sw = new Float32Array(buf.slice(o2+nv*4, o2+nv*4+nv*16));
    g.setAttribute('skinIndex', new THREE.BufferAttribute(new Uint16Array(si),4)); g.setAttribute('skinWeight', new THREE.BufferAttribute(sw,4)); }
  // colours sampled from Valve's textures, one RGB per vertex: set 0 = RED skin, set 1 = BLU skin
  const colors=[]; let oc = off+nv*24+nt*12+(head.skin?nv*20:0); for(let k=0;k<(head.colors||0);k++){ colors.push(new Uint8Array(buf.slice(oc, oc+nv*3))); oc+=nv*3; }
  st.geoms[name] = {geom:g, bones:head.bones, colors}; return st.geoms[name];
}
async function modelGeom(name){ return (await modelData(name)).geom; }
function teamGeom(d, team){ if(!d.colors.length) return d.geom; const k=Math.min(d.colors.length-1, team===3?1:0); d.byTeam=d.byTeam||{}; if(!d.byTeam[k]){ const g=d.geom.clone(); g.setAttribute('color', new THREE.BufferAttribute(d.colors[k],3,true)); d.byTeam[k]=g; } return d.byTeam[k]; }
async function mapMesh(name){
  const {head, buf, off} = await loadBin('/api/mesh/'+encodeURIComponent(name));
  if(!head.nt) throw new Error('empty mesh');
  const pos = new Float32Array(buf.slice(off, off+head.nt*36));
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(pos,3)); g.computeVertexNormals();
  const mat=new THREE.MeshLambertMaterial({color:reviewScene?0x394e66:head.estimated?0xc9b99a:0xaab0bb,side:THREE.DoubleSide});
  if(reviewScene){
    const tile=document.createElement('canvas'); tile.width=128; tile.height=128;
    const ctx=tile.getContext('2d');
    ctx.fillStyle='#c4cddd'; ctx.fillRect(0,0,128,128);
    ctx.fillStyle='#829ab3'; ctx.fillRect(0,0,2,128); ctx.fillRect(0,0,128,2);
    ctx.fillStyle='#a9bbca'; ctx.fillRect(62,62,5,1); ctx.fillRect(64,60,1,5);
    const tex=new THREE.CanvasTexture(tile); tex.wrapS=tex.wrapT=THREE.RepeatWrapping;
    const normal=g.getAttribute('normal').array, uv=[];
    for(let j=0;j<pos.length;j+=3){
      const floor=Math.abs(normal[j+2])>.6;
      uv.push((floor||Math.abs(normal[j+1])>.6?pos[j]:pos[j+1])/96,(floor?pos[j+1]:pos[j+2])/96);
    }
    g.setAttribute('uv',new THREE.Float32BufferAttribute(uv,2)); mat.map=tex;
  }
  const mesh=new THREE.Mesh(g,mat); mesh.userData.estimated=head.estimated; mesh.userData.demos=head.demos; return mesh;
}

const reviewScene=new URLSearchParams(location.search).get('embed')==='1';
{ const P=viewPrefs(); Object.assign(st.opts,{map:P.map,models:P.models,hitbox:P.hitbox,viewmodel:P.viewmodel}); }     // what you switched off last time stays off
// who is who: the player you read and the one he fights get their own, very different colours (prefs in common.js): glow on the model + a ring on the floor
const rings={};
// camera choices: 'orbit' (follow), 'ego' (through the eyes of the watching player V.a), 'ego_b' (through the eyes of the player being read, V.b: no arm + knife there)
const egoIdx=()=>st.egoOf==='b'&&V&&V.b!=null?V.b:V&&V.a;
const camValue=()=>st.cam==='orbit'?'orbit':(st.egoOf==='b'?'ego_b':'ego');
function applyCamValue(v){ st.cam=v==='orbit'?'orbit':'ego'; st.egoOf=v==='ego_b'?'b':'a'; if(st.cam==='orbit') st._tgt=null; }
const vmShown=()=>st.opts.viewmodel&&st.cam==='ego'&&st.egoOf!=='b';
function roleOf(i){ const P=viewPrefs(); return !V||!P.highlight?null:i===V.b?P.subject:i===V.a?P.opponent:null; }
function applyRole(m,i,team){ const sk=m.userData.sk; if(sk&&sk.material&&sk.material.emissive){ const c=roleOf(i), mat=sk.material;
    if(c){ mat.emissive.set(c); mat.emissiveIntensity=.6; } else if(reviewScene){ mat.emissive.setHex(team===3?0x153e5b:0x672b28); mat.emissiveIntensity=.65; } else { mat.emissive.setHex(0); mat.emissiveIntensity=1; } } }
function ringFor(i,color,p){ let r=rings[i]; if(!color){ if(r) r.visible=false; return; }
  if(!r){ r=new THREE.Mesh(new THREE.RingGeometry(30,40,48), new THREE.MeshBasicMaterial({color, side:THREE.DoubleSide, transparent:true, opacity:.95, depthWrite:false})); r.renderOrder=3; rings[i]=r; scene.add(r); }
  r.material.color.set(color); r.position.set(p.x,p.y,p.z+2); r.visible=true; }
function init(container){
  if (st.ready) return;
  canvas = document.createElement('canvas'); canvas.style.cssText='position:absolute;inset:0;width:100%;height:100%;display:block';
  container.appendChild(canvas);
  renderer = new THREE.WebGLRenderer({canvas, antialias:true, preserveDrawingBuffer:true});
  scene = new THREE.Scene(); scene.background = new THREE.Color(reviewScene?0x0b162b:0xdfe4ec);
  if(reviewScene){
    const points=[];
    for(let i=0;i<1800;i++){
      const angle=i*2.399963, z=(i+.5)/1800, radius=Math.sqrt(1-z*z);
      points.push(18000*radius*Math.cos(angle),18000*radius*Math.sin(angle),18000*z);
    }
    const sky=new THREE.BufferGeometry();
    sky.setAttribute('position',new THREE.Float32BufferAttribute(points,3));
    scene.add(new THREE.Points(sky,new THREE.PointsMaterial({color:0xb7d7ff,size:16})));
  }
  THREE.Object3D.DEFAULT_UP.set(0,0,1);
  camera = new THREE.PerspectiveCamera(60, 1, 1, 30000); camera.up.set(0,0,1); scene.add(camera);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8890a0, 1.25));
  vmScene = new THREE.Scene(); vmCam = new THREE.PerspectiveCamera(60,1,0.5,200); vmScene.add(vmCam); vmScene.add(new THREE.HemisphereLight(0xffffff, 0x666a74, 1.6)); const vl=new THREE.DirectionalLight(0xffffff,1.2); vl.position.set(-1,1,1); vmScene.add(vl); renderer.autoClear=false;
  const sun = new THREE.DirectionalLight(0xffffff, 1.4); sun.position.set(-1,-0.6,2); scene.add(sun);
  playerGroup = new THREE.Group(); arrowGroup = new THREE.Group(); hitGroup = new THREE.Group(); scene.add(playerGroup, arrowGroup, hitGroup);
  controls = new OrbitControls(camera, canvas); controls.enableDamping = false; controls.mouseButtons = {LEFT:THREE.MOUSE.ROTATE, MIDDLE:THREE.MOUSE.ROTATE, RIGHT:THREE.MOUSE.PAN};   // Blender-like: middle (or left) drag orbits, right drag / shift pans, wheel zooms
  controls.addEventListener('start',()=>{ st.manual=true; });
  // ego view: press and hold on the picture = 2x speed while you hold (follow / free camera: holding rotates it instead, so nothing happens there)
  { const release=()=>Viewer.fast(false);
    canvas.addEventListener('pointerdown',e=>{ if(e.button===0&&st.cam==='ego'&&V) Viewer.fast(true); });
    addEventListener('pointerup',release); addEventListener('pointercancel',release); addEventListener('blur',release); canvas.addEventListener('contextmenu',release); }
  addEventListener('keydown', e=>{ if(!st.active||st.cam!=='orbit'||/INPUT|SELECT|TEXTAREA/.test((e.target||{}).tagName||'')) return; if(e.key==='f'||e.key==='F'||e.key==='.'){ setOrbitTarget(true); render(); } }); controls.addEventListener('change', ()=>render());
  labels = document.createElement('div'); labels.style.cssText='position:absolute;inset:0;pointer-events:none;overflow:hidden;font:11px sans-serif'; container.appendChild(labels);
  hud = document.createElement('div'); hud.style.cssText='position:absolute;left:10px;bottom:64px;padding:3px 8px;background:rgba(0,0,0,.55);color:#fff;border-radius:6px;font:12px sans-serif;pointer-events:none'; container.appendChild(hud);
  buildPanel(container); buildViewmodel();
  st.observer=new ResizeObserver(()=>{if(st.active){resize(); render();}});
  st.observer.observe(container);
  st.ready = true;
}

function buildPanel(container){
  const panel=document.createElement('details');
  panel.className='v3panel';
  const summary=document.createElement('summary');
  summary.textContent='3D settings';
  const p=document.createElement('div');
  p.className='v3panel-options';
  panel.append(summary,p);
  const row = (label, key) => { const l=document.createElement('label'); l.style.cssText='display:flex;gap:6px;align-items:center;margin:2px 0;cursor:pointer'; const c=document.createElement('input'); c.type='checkbox'; c.checked=st.opts[key]; c.onchange=()=>{st.opts[key]=c.checked; setViewPref({[key]:c.checked}); st.arrowKey=''; applyOpts(); update(V);}; l.append(c, label); return l; };
  const sel = (label, opts, cur, fn) => { const l=document.createElement('label'); l.style.cssText='display:flex;gap:6px;align-items:center;margin:4px 0'; const s=document.createElement('select'); for(const [v,t] of opts){ const o=document.createElement('option'); o.value=v; o.textContent=t; if(v===cur) o.selected=true; s.append(o);} s.onchange=()=>fn(s.value); l.append(label, s); return l; };
  const jump=document.createElement('button'); jump.textContent='⌖ jump to them'; jump.title='orbit view: put the camera back above the two of you (key F). The camera follows them while it plays.'; jump.onclick=()=>{ if(st.cam!=='orbit'){ applyCamValue('orbit'); camSel.querySelector('select').value='orbit'; setCam(); } setOrbitTarget(true); update(V); };
  const camSel=sel('camera',[['ego','your eyes'],['ego_b','his eyes'],['orbit','follow (orbit)']],camValue(),v=>{applyCamValue(v); if(reviewScene) setViewPref({cam:v}); setCam(); update(V);});
  p.append(camSel, jump,
    row('map','map'), row('models','models'), row('hitboxes','hitbox'), row('arm + knife','viewmodel'),
    sel('',[['knife','knife'],['kunai','kunai']],st.weapon,v=>{st.weapon=v; buildViewmodel();render();}));
  const who=document.createElement('label'); who.style.cssText='display:flex;gap:6px;align-items:center;cursor:pointer'; who.title='colour the player you recognize and the player he fights (same colours in the top-down view and Swipe)';
  const hi=document.createElement('input'); hi.type='checkbox'; hi.checked=viewPrefs().highlight; hi.onchange=()=>{ setViewPref({highlight:hi.checked}); st.arrowKey=''; update(V); render(); }; who.append(hi,'who is who');
  const pick=(key,title)=>{ const i=document.createElement('input'); i.type='color'; i.value=viewPrefs()[key]; i.title=title; i.style.cssText='width:26px;height:22px;padding:0;border:1px solid #888;border-radius:4px;background:none'; i.oninput=()=>{ setViewPref({[key]:i.value}); update(V); render(); }; return i; };
  p.append(who,pick('subject','colour of the player you recognize'),pick('opponent','colour of the player he fights'));
  const f=document.createElement('label'); f.style.cssText='display:flex;gap:6px;align-items:center'; const r=document.createElement('input'); r.type='range'; r.style.width='70px'; r.min=70; r.max=120; r.value=st.hfov; r.oninput=()=>{st.hfov=+r.value; resize(); render();}; f.append('FOV', r); p.append(f);
  const f2=document.createElement('label'); f2.style.cssText='display:flex;gap:6px;align-items:center'; const r2=document.createElement('input'); r2.type='range'; r2.style.width='70px'; r2.min=54; r2.max=120; r2.value=st.vmfov; r2.title='viewmodel_fov (game default 54; higher = smaller arm)'; r2.oninput=()=>{st.vmfov=+r2.value; render();}; f2.append('arm FOV', r2); p.append(f2);
  container.appendChild(panel); st.panel=panel;
}

function applyOpts(){ if(mapObj) mapObj.visible=st.opts.map; if(viewmodel) viewmodel.visible = vmShown(); hitGroup.visible=st.opts.hitbox; labels.style.display='block'; }
function setCam(){ controls.enabled = st.cam==='orbit'; applyOpts(); }

// ---- view model: the REAL spy arms + knife / kunai (tools/extract_vm.py: c_spy_arms, the weapon bone-merged onto them) with TF2's own knife animations
// (knife_idle, knife_stab_a / b, knife_backstab, hand raised: knife_backstab_up / idle / down). Falls back to simple shapes when the files are missing.
// Mesh axes = game axes relative to the eye (x forward, y left, z up) -> camera space (x right, y up, -z forward) = (-y, z, -x).
let vmBuild=0;                                   // the newest build wins: update() may ask again while the models are still loading
async function buildViewmodel(){
  const mine=++vmBuild, team=V&&V.meta.cols[V.a]?V.meta.cols[V.a].team:2;
  const grp=new THREE.Group(); grp.userData.team=team;
  try{
    const arms=await modelData('vm_spy'), wpn=await modelData('vm_'+st.weapon), A=await animData('vm_spy');
    if(!A) throw new Error('no view model animations');
    if(mine!==vmBuild) return;
    const sk=buildSkinned(arms, 0x2a2f3a); sk.material=new THREE.MeshStandardMaterial({color:0x2a2f3a, roughness:.85});
    const km=new THREE.SkinnedMesh(wpn.geom, new THREE.MeshStandardMaterial({color:0xd9dde4, metalness:.4, roughness:.3})); km.frustumCulled=false; km.bind(sk.skeleton, new THREE.Matrix4()); sk.add(km);
    const rig=sk.userData.rig; rig.amap=A.head.bones.map(n=>rig.byName[n]); sk.userData.anim=A;
    const g=new THREE.Group(); g.matrixAutoUpdate=false; g.matrix.set(0,-1,0,0, 0,0,1,0, -1,0,0,0, 0,0,0,1); g.add(sk); grp.add(g);
    if(viewmodel) vmScene.remove(viewmodel);
    viewmodel=grp; st.vm={sk, A}; vmPose();
  }catch(e){ console.warn('view model:', e); if(mine===vmBuild) await buildViewmodelShapes(); return; }
  vmScene.add(viewmodel); viewmodel.visible = vmShown(); render();
}
function vmClip(){
  const VV=Viewer.state; if(!VV) return ['knife_idle',0]; const t=VV.t, bs=VV.bs, a=VV.a;
  let stab=null; for(const e of VV.meta.events){ if(e.t==='death'&&e.a===a&&e.stab&&t>=e.b&&(t-e.b)*bs<0.9&&(!stab||e.b>stab)) stab=e.b; }
  if(stab!=null) return ['knife_backstab',(t-stab)*bs];
  if(a===VV.meta.rec&&VV.meta.presses){ let k=-1; for(let n=0;n<VV.meta.presses.length;n++){ if(VV.meta.presses[n]<=t) k=n; else break; } if(k>=0&&(t-VV.meta.presses[k])*bs<0.8) return [k%2?'knife_stab_b':'knife_stab_a',(t-VV.meta.presses[k])*bs]; }
  const up=c=>{ const v=Viewer.st(a,c); return v!=null&&(v&64); };
  if(up(t)){ let k=0; while(k<40&&up(t-k-1)) k++; return k*bs<0.55?['knife_backstab_up',k*bs]:['knife_backstab_idle',t*bs]; }
  let k=0; while(k<12&&!up(t-k-1)) k++; if(k<12) return ['knife_backstab_down',k*bs];
  return ['knife_idle',t*bs];
}
function vmPose(){ if(!st.vm) return; const {sk, A}=st.vm, rig=sk.userData.rig; const [name, ts]=vmClip(); const cl=A.head.clips[name]||A.head.clips.knife_idle; if(!cl) return;
  const Q=new Float32Array(A.nb*4), P=new Float32Array(A.nb*3); sampleClip(A, cl, ts*cl.fps, Q, P, 1); const q=new THREE.Quaternion();
  for(let b=0;b<A.nb;b++){ const bo=rig.bones[rig.amap[b]]; if(!bo||JIGGLE.test(bo.name)) continue; bo.quaternion.copy(q.set(Q[b*4],Q[b*4+1],Q[b*4+2],Q[b*4+3]).normalize()); bo.position.set(P[b*3],P[b*3+1],P[b*3+2]); } }
// fallback: forearm + hand (simple shapes) holding the knife / kunai mesh
async function buildViewmodelShapes(){
  if (viewmodel) { vmScene.remove(viewmodel); }
  viewmodel = new THREE.Group();
  const d = await modelData('vm_'+st.weapon); const team = V&&V.meta.cols[V.a]?V.meta.cols[V.a].team:2;
  const mesh = new THREE.Mesh(teamGeom(d, team), new THREE.MeshStandardMaterial({vertexColors:true, roughness:.55, metalness:.15}));
  mesh.applyMatrix4(new THREE.Matrix4().set(0,-1,0,0, 0,0,1,0, -1,0,0,0, 0,0,0,1));   // game (x fwd, y left, z up) -> camera (x right, y up, -z fwd)
  viewmodel.add(mesh); viewmodel.userData.team=team;
  vmScene.add(viewmodel); viewmodel.visible = vmShown(); render();
}

// FOV like TF2: the number is the horizontal FOV of a 4:3 screen, wider screens see more to the sides (Hor+). Viewmodel FOV: the 'arm FOV' slider (default 90).
const vfov = h => 2*Math.atan(Math.tan(h*Math.PI/360)*0.75)*180/Math.PI;
const VM_FOV = 90;
function resize(){ if(!renderer) return; const w=canvas.parentElement.clientWidth, h=canvas.parentElement.clientHeight; renderer.setSize(w,h,false); camera.aspect=w/h; camera.fov = vfov(st.hfov); camera.updateProjectionMatrix(); }
function render(){ if(!renderer||!st.active) return; renderer.clear(); renderer.render(scene, camera); if(viewmodel&&viewmodel.visible&&((Viewer.pos(V.a,V.t)||{}).cls===8||V.sim)){ vmCam.fov=vfov(st.vmfov||VM_FOV); vmCam.aspect=camera.aspect; vmCam.updateProjectionMatrix(); renderer.clearDepth(); renderer.render(vmScene, vmCam); } placeLabels(); }

function simPos(){ const g=V.sim; if(!g) return null; const k=Math.max(0,Math.min(g.path.length-1,V.t-g.s0)); const k0=Math.floor(k), w=k-k0, q0=g.path[k0], q1=g.path[Math.min(g.path.length-1,k0+1)];
  const z=Viewer.pos(V.a,g.s0)||Viewer.pos(V.a,V.t); const dy=((q1[2]-q0[2]+540)%360)-180; return {x:q0[0]+(q1[0]-q0[0])*w, y:q0[1]+(q1[1]-q0[1])*w, z:z?z.z:0, yaw:q0[2]+dy*w}; }
function setEgo(){
  const a=egoIdx(), i=Math.round(V.t); let p=Viewer.pos(a, V.t); if(!p) return false;
  let pitch=Viewer.state.T.pitch[i*V.m+a]/100; const sp=st.egoOf==='b'?null:simPos();
  if(sp){ const pb=Viewer.pos(V.b,V.t); p={...p, x:sp.x, y:sp.y, yaw:pb?Math.atan2(pb.y-sp.y,pb.x-sp.x)*180/Math.PI:sp.yaw}; pitch = pb ? Math.atan2((p.z+(EYE[p.cls]||68))-(pb.z+45), Math.max(20,Math.hypot(pb.x-sp.x,pb.y-sp.y)))*180/Math.PI : 0; }   // camera of the scripted spy kept ON him (a viewing aid; the scripted spy's own view turns at human speed and is what the stab test uses)
  const yaw=p.yaw*Math.PI/180, pi=(pitch===-327.68?0:pitch)*Math.PI/180;
  camera.position.set(p.x, p.y, p.z+(EYE[p.cls]||68));
  const d=new THREE.Vector3(Math.cos(pi)*Math.cos(yaw), Math.cos(pi)*Math.sin(yaw), -Math.sin(pi)); camera.lookAt(camera.position.clone().add(d)); return true;
}
// The automatic camera (first placement, 'jump to them', following) does not sit inside walls: it is pulled in to the first wall between it and the pair, and swings back out
// when the wall is gone. As soon as you drag, pan or zoom it yourself it stops doing that (st.manual) until 'jump to them' / F, so by hand you can still go through walls.
const wallRay=new THREE.Raycaster(); let wantOff=null, hitD=Infinity, hitN=0;
function bounceOffWalls(c){
  if(!mapObj||!st.opts.map||!wantOff) return;
  const want=wantOff.length(); if(want<1) return;
  if(hitN--<=0){ hitN=3;                                                          // the map is one big mesh: one ray every 4th frame is enough
    wallRay.set(c, wantOff.clone().normalize()); wallRay.far=want; const hit=wallRay.intersectObject(mapObj,false)[0];
    hitD=hit?Math.max(50,hit.distance-16):Infinity; }
  if(hitD<want) camera.position.copy(c).addScaledVector(wantOff.clone().normalize(),hitD);
}
function setOrbitTarget(first){
  const pa=Viewer.pos(V.a,V.t), pb=Viewer.pos(V.b,V.t), target=pa||pb;
  if(!target) return;
  const c=pa&&pb?new THREE.Vector3((pa.x+pb.x)/2,(pa.y+pb.y)/2,(pa.z+pb.z)/2+40):new THREE.Vector3(target.x,target.y,target.z+40);
  // the camera FOLLOWS the pair: it keeps its offset to the midpoint, so you never chase it (TODO viewer: non-ego view). First time / 'jump to them' / F: high behind-the-shoulder view
  if(first||!st._tgt){ const dd=pa&&pb?Math.hypot(pa.x-pb.x,pa.y-pb.y):0; const R=Math.max(260, dd*0.9+180); const yaw=target.yaw*Math.PI/180; camera.position.set(c.x-Math.cos(yaw)*R*0.6, c.y-Math.sin(yaw)*R*0.6, c.z+R*0.95);
    st.manual=false; wantOff=camera.position.clone().sub(c); hitD=Infinity; hitN=0; }
  else if(st.manual){ camera.position.add(c.clone().sub(st._tgt)); wantOff=camera.position.clone().sub(c); }          // you moved it yourself: it follows with that offset and goes through walls
  else camera.position.copy(c).add(wantOff);
  if(!st.manual) bounceOffWalls(c);
  st._tgt=c.clone(); controls.target.copy(c); controls.update();
}

async function ensureMap(){ if(st.mapName===V.meta.map) return; st.mapName=V.meta.map; st.mapOk=false; st.mapState='loading map…'; if(mapObj){ scene.remove(mapObj); mapObj.geometry.dispose(); mapObj=null; } try{ mapObj=await mapMesh(V.meta.map); scene.add(mapObj); st.mapOk=true; applyOpts(); update(V); }catch(e){ st.mapState='no map geometry for '+V.meta.map+' (players still drawn)'; update(V); } }

const Q=(x,y,z,w)=>new THREE.Quaternion(x,y,z,w);
function buildSkinned(data, color, team){
  const bones=data.bones.map(b=>{ const bo=new THREE.Bone(); bo.name=b.name; bo.position.set(...b.pos); bo.quaternion.set(...b.quat); return bo; });
  const root=[]; data.bones.forEach((b,i)=>{ if(b.parent>=0) bones[b.parent].add(bones[i]); else root.push(bones[i]); });
  const tex=data.colors&&data.colors.length; const mesh=new THREE.SkinnedMesh(tex?teamGeom(data,team):data.geom, new THREE.MeshStandardMaterial(tex?{vertexColors:true, roughness:.8, metalness:0}:{color, roughness:.85, metalness:0}));
  if(reviewScene){mesh.material.emissive.setHex(team===3?0x153e5b:0x672b28);mesh.material.emissiveIntensity=.65;}
  root.forEach(r=>mesh.add(r)); mesh.updateMatrixWorld(true); mesh.frustumCulled=false;
  mesh.bind(new THREE.Skeleton(bones), new THREE.Matrix4());
  const rest=bones.map(b=>b.quaternion.clone()), wb=[]; data.bones.forEach((b,i)=>{ wb[i] = b.parent>=0 ? wb[b.parent].clone().multiply(rest[i]) : rest[i].clone(); });
  const byName={}; data.bones.forEach((b,i)=>byName[b.name]=i);
  mesh.userData.rig={bones, rest, wb, byName, parent:data.bones.map(b=>b.parent), phase:0, last:null};
  return mesh;
}
const AX={x:new THREE.Vector3(1,0,0), y:new THREE.Vector3(0,1,0)};
// world-axis delta applied to a bone at bind orientation: local = parentBind^-1 * R * bind
function delta(rig, name, axis, ang, ax2){ const i=rig.byName[name]; if(i==null) return; const R=new THREE.Quaternion().setFromAxisAngle(AX[axis], ang); if(ax2) R.multiply(new THREE.Quaternion().setFromAxisAngle(AX.x, ax2)); const p=rig.parent[i]; const pw = p>=0?rig.wb[p].clone().invert():new THREE.Quaternion(); rig.bones[i].quaternion.copy(pw.multiply(R).multiply(rig.wb[i])); }
// procedural gait from the RECORDED velocity (not from frame-to-frame distance): phase only moves forward with demo time, so scrubbing, seeking or 4x playback cannot make it jump;
// legs swing forward/back with the forward part of his velocity and out to the side with the sideways part (strafing), so a strafe no longer flips the cycle back and forth.
function pose(mesh, p, vel, dts){
  const rig=mesh.userData.rig; if(!rig) return; rig.bones.forEach((b,i)=>b.quaternion.copy(rig.rest[i]));
  const yaw=p.yaw*Math.PI/180; const f=vel.x*Math.cos(yaw)+vel.y*Math.sin(yaw), l=-vel.x*Math.sin(yaw)+vel.y*Math.cos(yaw); const sp=Math.hypot(f,l);
  rig.f = rig.f==null?f:rig.f+(f-rig.f)*Math.min(1,dts*12); rig.l = rig.l==null?l:rig.l+(l-rig.l)*Math.min(1,dts*12);   // smoothed over ~0.1 s of demo time
  const s=Math.hypot(rig.f,rig.l); rig.phase=(rig.phase||0)+dts*s/62*Math.PI;
  const amp=0.7*Math.min(1,s/230), fx=s>1?rig.f/s:0, lx=s>1?rig.l/s:0, ph=rig.phase, sn=Math.sin(ph);
  const knee=x=>Math.max(0,Math.sin(x))*1.0*Math.min(1,s/230);
  delta(rig,'bip_hip_L','y',-amp*fx*sn, amp*lx*0.55*sn); delta(rig,'bip_hip_R','y', amp*fx*sn, -amp*lx*0.55*sn);
  delta(rig,'bip_knee_L','y', knee(ph+Math.PI/2)); delta(rig,'bip_knee_R','y', knee(ph+Math.PI*1.5));
  delta(rig,'bip_foot_L','y',-0.3*knee(ph+Math.PI/2)); delta(rig,'bip_foot_R','y',-0.3*knee(ph+Math.PI*1.5));
  delta(rig,'bip_upperArm_L','y', 0.4*amp*fx*sn); delta(rig,'bip_lowerArm_L','y',-0.25-0.2*Math.min(1,s/230));
  delta(rig,'bip_upperArm_R','y',-0.4*amp*fx*sn); delta(rig,'bip_lowerArm_R','y',-0.25-0.2*Math.min(1,s/230));
  const pitch=(p.pitch||0)*Math.PI/180; delta(rig,'bip_neck','y',pitch*0.35); delta(rig,'bip_head','y',pitch*0.5);
}
function velOf(col, t){ const a=Viewer.pos(col,t-1), b=Viewer.pos(col,t+1); if(!a||!b) return {x:0,y:0}; const bs=Viewer.state.bs; const vx=(b.x-a.x)/(2*bs), vy=(b.y-a.y)/(2*bs); return Math.hypot(vx,vy)>900?{x:0,y:0}:{x:vx,y:vy}; }

// ---- real TF2 animations (tools/extract_anims.py -> assets/models/<class>_anim.bin): run / crouch-walk 3x3 blends by his real velocity,
// stand idle, jump float, the melee swing (arms layer), the backstab (Melee_Overhand_Swing, the knife's ACT_MP_ATTACK_STAND_MELEE_SECONDARY) and the backstab death.
const MAXSPD={1:400,2:300,3:240,4:280,5:320,6:230,7:300,8:320,9:300};
function animData(file){ st.anims=st.anims||{}; if(!(file in st.anims)) st.anims[file]=(async()=>{        // one promise per file: concurrent callers share it
  try{ const {head, buf, off}=await loadBin('/assets/models/'+file+'_anim.bin'); const data=buf.slice(off); const nb=head.bones.length;
    for(const c of Object.values(head.clips)){ c.Q=new Int16Array(data, c.q, c.frames*nb*4); c.P=new Int16Array(data, c.p, c.frames*nb*3); }
    return {head, nb}; }catch(e){ return false; } })();
  return st.anims[file]; }
function sampleClip(A, c, u, Q, P, w){
  // q and -q are the same rotation: before blending two frames or adding a clip to the accumulated pose, put the quaternion on the SAME side
  // (dot >= 0). Without this, blends of clips stored in opposite hemispheres cancel out and the normalised result is a random rotation
  // (the scout 'spasm': median 27 deg of bone rotation per quarter block, up to 180 deg; 2026-11-27).
  const F=c.frames, nb=A.nb; let f0=Math.floor(u), a=u-f0;
  if(c.loop){ f0=((f0%F)+F)%F; } else if(f0>=F-1){ f0=F-1; a=0; } else if(f0<0){ f0=0; a=0; }
  const f1=c.loop?(f0+1)%F:Math.min(F-1,f0+1), pa=w*(1-a)/16, pb=w*a/16;
  for(let b=0;b<nb;b++){ const i0=(f0*nb+b)*4, i1=(f1*nb+b)*4;
    const x0=c.Q[i0],y0=c.Q[i0+1],z0=c.Q[i0+2],w0=c.Q[i0+3]; let x1=c.Q[i1],y1=c.Q[i1+1],z1=c.Q[i1+2],w1=c.Q[i1+3];
    if(x0*x1+y0*y1+z0*z1+w0*w1<0){ x1=-x1; y1=-y1; z1=-z1; w1=-w1; }
    let sx=x0*(1-a)+x1*a, sy=y0*(1-a)+y1*a, sz=z0*(1-a)+z1*a, sw=w0*(1-a)+w1*a; const n=Math.hypot(sx,sy,sz,sw)||1; sx/=n; sy/=n; sz/=n; sw/=n;
    const k=b*4; if(Q[k]*sx+Q[k+1]*sy+Q[k+2]*sz+Q[k+3]*sw<0){ sx=-sx; sy=-sy; sz=-sz; sw=-sw; }
    Q[k]+=sx*w; Q[k+1]+=sy*w; Q[k+2]+=sz*w; Q[k+3]+=sw*w;
    const j0=(f0*nb+b)*3, j1=(f1*nb+b)*3; for(let m=0;m<3;m++) P[b*3+m]+=c.P[j0+m]*pa+c.P[j1+m]*pb; } }
function gestureOf(i, t, bs){
  // his knife hits / stabs (death + hurt events with the knife) and, for the recorder, his knife presses: the newest one that is still playing
  const VV=Viewer.state; let best=null;
  for(const e of VV.meta.events){ if(e.a!==i||e.v===i) continue; if(!(e.stab||e.w==='knife'||(e.w||'').includes('knife'))) continue; const dt=(t-e.b)*bs; if(dt>=0&&dt<1.0&&(!best||e.b>best.b)) best={b:e.b, stab:!!e.stab}; }
  if(i===VV.meta.rec&&VV.meta.presses){ for(const b of VV.meta.presses){ const dt=(t-b)*bs; if(dt>=0&&dt<0.85&&(!best||b>best.b)) best={b, stab:false}; } }
  return best; }
function animPose(mesh, i, p){
  const rig=mesh.userData.rig, A=mesh.userData.anim; if(!rig||!A) return false;
  const VV=Viewer.state, bs=VV.bs, t=VV.t, H=A.head, nb=A.nb;
  const sb=Viewer.st(i,t); const melee = sb==null ? (p.cls===8) : !!(sb&3);
  let slot = melee?'MELEE':H.gun; if(!H.grids['run_'+slot]) slot='MELEE';
  // velocity over +-3 blocks (0.36 s): +-1 block is dominated by demo jitter and flipped the run direction between frames
  let vx=0, vy=0; for(const K of [3,2,1]){ const pa=Viewer.pos(i, Math.max(0,t-K)), pb=Viewer.pos(i, Math.min(VV.n-1,t+K)); if(pa&&pb){ vx=(pb.x-pa.x)/(2*K*bs); vy=(pb.y-pa.y)/(2*K*bs); break; } }
  if(Math.hypot(vx,vy)>1100){ vx=0; vy=0; }
  const yaw=p.yaw*Math.PI/180, c=Math.cos(yaw), s=Math.sin(yaw), ms=MAXSPD[p.cls]||300;
  let mx=(vx*c+vy*s)/ms, my=(vx*s-vy*c)/ms; const mag=Math.hypot(mx,my); if(mag>1){ mx/=mag; my/=mag; }       // move_x forward, move_y to his right
  let zb=p.z, za=p.z; for(let k=1;k<=8;k++){ const r0=Viewer.pos(i,Math.max(0,t-k)), r1=Viewer.pos(i,Math.min(VV.n-1,t+k)); if(r0) zb=Math.min(zb,r0.z); if(r1) za=Math.min(za,r1.z); }
  const air = p.z-Math.max(zb,za)>14;                                   // higher than his lowest point before AND after: a jump, not stairs
  const cont = rig.lastT!=null && Math.abs(t-rig.lastT)<6;                 // continuous playback (not a seek): smooth the blend inputs over ~0.1 s of demo time
  if(cont){ const g=H.grids['run_'+slot]; rig.cyc=(rig.cyc||0)+Math.hypot(vx,vy)*(t-rig.lastT)*bs/(g?g.stride:180); }
  const kS = cont ? Math.min(1, Math.abs(t-rig.lastT)*bs/0.1) : 1;
  rig.smx = cont&&rig.smx!=null ? rig.smx+(mx-rig.smx)*kS : mx; rig.smy = cont&&rig.smy!=null ? rig.smy+(my-rig.smy)*kS : my;
  rig.airW = cont&&rig.airW!=null ? rig.airW+((air?1:0)-rig.airW)*kS : (air?1:0);
  mx=rig.smx; my=rig.smy; const smag=Math.hypot(mx,my);
  rig.lastT=t;
  const Q=new Float32Array(nb*4), P=new Float32Array(nb*3), ts=t*bs;
  const clip=n=>H.clips[n];
  const jcl=clip('a_jumpfloat_'+slot)||clip('airwalk_'+slot); const wAir=jcl?rig.airW:0;      // jump and run cross-fade instead of switching
  if(wAir>0.001) sampleClip(A, jcl, ts*jcl.fps, Q, P, wAir);
  if(wAir<0.999){ const wg=1-wAir;
    const g=H.grids['run_'+slot], idle=clip('stand_'+slot), wi=idle?Math.max(0,Math.min(1,1-smag/0.15)):0;
    if(idle&&wi>0) sampleClip(A, idle, ts*idle.fps, Q, P, wi*wg);
    if(g&&wi<1){ const rx=Math.max(0,Math.min(2,mx+1)), cy=Math.max(0,Math.min(2,my+1)); const r0=Math.min(1,Math.floor(rx)), c0=Math.min(1,Math.floor(cy)), ar=rx-r0, ac=cy-c0;
      for(const [r,cc,w] of [[r0,c0,(1-ar)*(1-ac)],[r0+1,c0,ar*(1-ac)],[r0,c0+1,(1-ar)*ac],[r0+1,c0+1,ar*ac]]){ if(w<=0) continue; const cl=clip(g.anims[r][cc]); sampleClip(A, cl, (rig.cyc%1)*cl.frames, Q, P, w*(1-wi)*wg); } }
  }
  // gesture: a knife swing / the backstab, arms only (the layer's own per-bone weights)
  const ge=gestureOf(i,t,bs); const gc=ge?(ge.stab&&clip('armslayer_melee_Overhand_swing')?clip('armslayer_melee_Overhand_swing'):clip('armslayer_melee_swing')):null;
  let GQ=null, GP=null; if(gc&&melee){ GQ=new Float32Array(nb*4); GP=new Float32Array(nb*3); sampleClip(A, gc, (t-ge.b)*bs*gc.fps, GQ, GP, 1); }
  const q=new THREE.Quaternion(), g2=new THREE.Quaternion();
  for(let b=0;b<nb;b++){ q.set(Q[b*4],Q[b*4+1],Q[b*4+2],Q[b*4+3]).normalize(); let px=P[b*3],py=P[b*3+1],pz=P[b*3+2];
    if(GQ){ const w=gc.weights[b]; if(w>0){ g2.set(GQ[b*4],GQ[b*4+1],GQ[b*4+2],GQ[b*4+3]).normalize(); q.slerp(g2,w); px+= (GP[b*3]-px)*w; py+=(GP[b*3+1]-py)*w; pz+=(GP[b*3+2]-pz)*w; } }
    const bo=rig.bones[rig.amap[b]]; if(!bo) continue; if(JIGGLE.test(bo.name)) continue; bo.quaternion.copy(q); bo.position.set(px,py,pz); }
  return true; }
// jiggle bones (the scout's dog tags): driven by physics in the game, their animation tracks are noise (up to 175 deg per frame); left in the bind pose
const JIGGLE=/dogtag|jiggle/i;
// the victim of a backstab: his death animation at the spot where he died (the demo has no positions after a death)
function deathPose(mesh, i){ const rig=mesh.userData.rig, A=mesh.userData.anim; if(!rig||!A) return null; const VV=Viewer.state, t=VV.t, bs=VV.bs; const cl=A.head.clips.primary_death_backstab; if(!cl) return null;
  const e=VV.meta.events.find(e=>e.t==='death'&&e.v===i&&e.stab&&t>=e.b&&(t-e.b)*bs<cl.frames/cl.fps+0.4); if(!e) return null;
  const p=Viewer.pos(i,e.b-1)||Viewer.pos(i,e.b-2); if(!p) return null;
  const Q=new Float32Array(A.nb*4), P=new Float32Array(A.nb*3); sampleClip(A, cl, (t-e.b)*bs*cl.fps, Q, P, 1); const q=new THREE.Quaternion();
  for(let b=0;b<A.nb;b++){ const bo=rig.bones[rig.amap[b]]; if(!bo||JIGGLE.test(bo.name)) continue; bo.quaternion.copy(q.set(Q[b*4],Q[b*4+1],Q[b*4+2],Q[b*4+3]).normalize()); bo.position.set(P[b*3],P[b*3+1],P[b*3+2]); }
  return p; }

// ---- weapons in the hands (TODO 11): the active weapon's world model by item index (pstate 'wd'), bone-merged like the engine does (tools/weapons.py)
const WPN_MAT=new THREE.MeshStandardMaterial({color:0x6b6f78, metalness:.45, roughness:.45});
function weaponMesh(file, wd){ st.wpn=st.wpn||{}; const k=file+'/'+wd; if(!(k in st.wpn)) st.wpn[k]=(async()=>{ try{
    const {head, buf, off}=await loadBin('/api/weapon/'+file+'/'+wd); if(!head||!head.nv) return null; const nv=head.nv, nt=head.nt;
    const g=new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(buf.slice(off, off+nv*12)),3)); g.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(buf.slice(off+nv*12, off+nv*24)),3));
    g.setIndex(new THREE.BufferAttribute(new Uint32Array(buf.slice(off+nv*24, off+nv*24+nt*12)),1));
    const inv=new THREE.Matrix4().set(...head.bind).invert(); return {geom:g, bone:head.bone, inv, model:head.model}; }catch(e){ return null; } })();
  return st.wpn[k]; }
function attachWeapon(hold, sk, i){ const T=Viewer.state.T; const wd=T.wd?T.wd[Math.max(0,Math.min(Viewer.state.n-1,Math.round(V.t)))*V.m+i]:-1;
  if(sk.userData.wd===wd) return; sk.userData.wd=wd; if(sk.userData.wpnObj){ sk.userData.wpnObj.parent&&sk.userData.wpnObj.parent.remove(sk.userData.wpnObj); sk.userData.wpnObj=null; }
  if(!(wd>0)) return;
  weaponMesh(hold.userData.file, wd).then(W=>{ if(!W||sk.userData.wd!==wd) return; const rig=sk.userData.rig, bi=rig.byName[W.bone]; if(bi==null) return;
    const m=new THREE.Mesh(W.geom, WPN_MAT.clone()); m.matrixAutoUpdate=false; m.matrix.copy(W.inv); m.frustumCulled=false; rig.bones[bi].add(m); sk.userData.wpnObj=m; m.userData.model=W.model; render(); }); }
function playerMesh(col, cls, team){
  let m=st.meshes[col]; const file=CLASS_FILE[cls]||'spy';
  if(m && m.userData.file===file){ return m; }
  if(m){ playerGroup.remove(m); st.meshes[col]=null; }
  const hold=new THREE.Group(); hold.userData.file=file; st.meshes[col]=hold; playerGroup.add(hold);
  modelData(file).then(d=>{ if(st.meshes[col]!==hold) return; const sk=buildSkinned(d, TEAM[team]||0x999999, team); hold.add(sk); hold.userData.sk=sk; render();
    animData(file).then(A=>{ if(!A) return; const rig=sk.userData.rig; rig.amap=A.head.bones.map(n=>rig.byName[n]); sk.userData.anim=A; if(V) update(V); }); }).catch(e=>{ st.err='model '+file+': '+e; });
  return hold;
}

function hitboxFor(col){ let h=st.meshes['hb'+col]; if(!h){ h=new THREE.Group(); const box=new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(48,48,82)), new THREE.LineBasicMaterial({color:0x111111})); box.position.z=41; h.add(box);
    const ray=new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0,0,68),new THREE.Vector3(110,0,68)]), new THREE.LineBasicMaterial({color:0xe0a000})); h.add(ray); h.userData.box=box; h.userData.ray=ray; st.meshes['hb'+col]=h; hitGroup.add(h); } return h; }

function hElement(tag,cls,text){
  const el=document.createElement(tag);
  el.className=cls;
  if(text) el.textContent=text;
  return el;
}
function placeLabels(){
  labels.replaceChildren();
  if(!V) return;
  const w=canvas.clientWidth, h=canvas.clientHeight;
  if(w<24||h<24) return;
  const scr=(x,y,z)=>{
    const v=new THREE.Vector3(x,y,z).project(camera);
    return v.z>1||v.z<-1?null:[(v.x+1)/2*w,(1-v.y)/2*h];
  };
  const placed=[];
  function place(box,q){
    if(!q||q[0]<0||q[0]>w||q[1]<0||q[1]>h) return;
    box.classList.add('projected-label');
    labels.append(box);
    const bw=box.offsetWidth, bh=box.offsetHeight;
    const candidates=[[-bw/2,-bh-6],[6,-bh],[-bw-6,-bh],[-bw/2,8],[-bw/2,-2*bh-12],[8,8],[-bw-8,8]];
    for(const [dx,dy] of candidates){
      const x=Math.max(2,Math.min(w-bw-2,q[0]+dx)), y=Math.max(2,Math.min(h-bh-2,q[1]+dy));
      if(placed.some(r=>x<r[2]+2&&x+bw>r[0]-2&&y<r[3]+2&&y+bh>r[1]-2)) continue;
      Object.assign(box.style,{left:x+'px',top:y+'px'});
      placed.push([x,y,x+bw,y+bh]);
      return;
    }
    box.remove();
  }
  const badge=new Map((st.badges||[]).map(b=>[b.i,b]));
  function participant(i,main){
    const c=V.meta.cols[i], p=c&&Viewer.pos(i,V.t);
    if(!p||(st.cam==='ego'&&i===egoIdx())) return;
    const B=badge.get(i);
    if(!(main?V.show.names:V.show.nearby)&&!B) return;
    const box=hElement('div','projected-person');
    if(B){
      const lv=LV[B.L.level]||{};
      const b=hElement('div','projected-level',B.big?lvName(B.L.level):(lv.tag||B.L.level));
      b.style.background=lvCol(B.L.level);
      if(B.big) b.append(hElement('small','projected-scope',Viewer.readScope(B.L)));
      box.append(b);
    }
    if(main?V.show.names:V.show.nearby){
      const n=hElement('div','projected-name');
      n.style.background=main?(roleOf(i)||'rgba(0,0,0,.78)'):'rgba(0,0,0,.56)';
      const text=hElement('span','projected-identity',c.name);
      text.title=c.name;
      n.append(text,hElement('span','',' · '+((Viewer.CLS2||{})[p.cls]||'')));
      box.append(n);
    }
    place(box,scr(p.x,p.y,p.z+90));
  }
  const main=[V.b,V.a].filter(i=>i!=null);
  for(const i of main) participant(i,true);
  for(const cue of st.alabels||[]){
    const el=hElement('div','projected-cue',cue.text);
    el.style.color=cue.col;
    place(el,scr(cue.x,cue.y,cue.z));
  }
  if(V.show.nearby) V.meta.cols.forEach((_,i)=>{ if(!main.includes(i)) participant(i,false); });
  const G=st.glyph; if(G&&st.cam==='ego'){ const c=scr(G.p.x,G.p.y,G.p.z+40), e=scr(G.p.x+G.v.x*0.15,G.p.y+G.v.y*0.15,G.p.z+40); const top=scr(G.p.x,G.p.y,G.p.z+80);
    if(c&&e&&top){ let dx=e[0]-c[0], dy=(e[1]-c[1])*0.5; const n=Math.hypot(dx,dy); if(n>0.5){ dx/=n; dy/=n; const body=Math.max(14,Math.abs(top[1]-c[1])*0.55); const len=22+70*Math.min(1,G.secs/1.0);
      const x0=c[0]+dx*body, y0=c[1]+dy*body, x1=x0+dx*len, y1=y0+dy*len, a=Math.atan2(dy,dx), hs=14;
      const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'); svg.setAttribute('width',w); svg.setAttribute('height',h); svg.style.cssText='position:absolute;left:0;top:0;overflow:visible';
      const hp=[[x1+Math.cos(a)*hs*.8,y1+Math.sin(a)*hs*.8],[x1+Math.cos(a+2.4)*hs,y1+Math.sin(a+2.4)*hs],[x1+Math.cos(a-2.4)*hs,y1+Math.sin(a-2.4)*hs]].map(q=>q.join(',')).join(' ');
      svg.innerHTML=`<line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}" stroke="#fff" stroke-width="10" stroke-linecap="round"/><line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}" stroke="${G.col}" stroke-width="6" stroke-linecap="round"/><polygon points="${hp}" fill="${G.col}" stroke="#fff" stroke-width="2"/>`;
      labels.append(svg); } } }
}

// ---- coach overlay: the SAME as the 2D map (Viewer.counterPath / Viewer.strafe / Viewer.dlevel): level badge over his head, short arrow at his side, one dotted line for the stab of his level
function tube(points, color, radius){ if(points.length<2) return null; const curve=new THREE.CatmullRomCurve3(points); const g=new THREE.TubeGeometry(curve, Math.max(8,points.length*3), radius, 6, false); return new THREE.Mesh(g, new THREE.MeshBasicMaterial({color, depthTest:false, transparent:true, opacity:.92})); }
function head(p, dir, color, size=9){ const c=new THREE.Mesh(new THREE.ConeGeometry(size*0.55,size*1.4,10), new THREE.MeshBasicMaterial({color, depthTest:false, transparent:true})); c.position.copy(p); c.quaternion.setFromUnitVectors(new THREE.Vector3(0,1,0), dir.clone().normalize()); return c; }
function dashes(points, color, radius){ const g=new THREE.Group(); const curve=points.length>2?new THREE.CatmullRomCurve3(points):new THREE.LineCurve3(points[0],points[1]); const L=curve.getLength(), n=Math.max(2,Math.floor(L/22)); for(let k=0;k<n;k++){ const a=k/n, b=Math.min(1,a+0.55/n); const seg=[curve.getPointAt(a),curve.getPointAt((a+b)/2),curve.getPointAt(b)]; const t=tube(seg,color,radius); if(t) g.add(t); } return g; }
function sharpDashes(pts, color, radius){ const g=new THREE.Group(); for(let k=0;k<pts.length-1;k++) g.add(dashes([pts[k],pts[k+1]],color,radius)); return g; }
function drawArrows(){
  while(arrowGroup.children.length){ const c=arrowGroup.children[0]; arrowGroup.remove(c); c.traverse(o=>{o.geometry?.dispose();o.material?.dispose();}); }
  st.alabels=[]; st.badges=[]; st.glyph=null;
  const cue=Viewer.reviewArrow()||(V.show.coach?Viewer.coachingArrow():null);
  if(cue){
    const pts=cue.pts.map(p=>new THREE.Vector3(p.x,p.y,p.z+28));
    const color=hexc(cue.color), end=pts.at(-1), dir=end.clone().sub(pts.at(-2));
    if(dir.lengthSq()>1){
      arrowGroup.add(tube(pts,color,3),head(end,dir,color,12));
      st.alabels.push({x:end.x,y:end.y,z:end.z+15,text:cue.label,col:cue.color});
    }
  }
  if(V.show.coach) for(const track of Viewer.recordedCoachingTrace()){
    const points=track.pts.map(p=>new THREE.Vector3(p.x,p.y,p.z+10));
    arrowGroup.add(tube(points,hexc(track.color),2.5));
  }
  const cols=V.meta.cols; if(!V.show.arrows&&!V.show.coach) return;
  const ego=st.cam==='ego'; const pa=Viewer.pos(V.a,V.t), pb=V.b!=null?Viewer.pos(V.b,V.t):null;
  // level badges over every enemy whose level in this demo is known (big for the one you fight)
  if(V.show.arrows) for(const i of [V.b,V.a]){ const L=i==null?null:Viewer.dlevel(i); if(L) st.badges.push({i,L,big:i===V.b}); }
  if(!pa||!pb) return;
  // the dotted line: where you go for the stab of his level
  const C=V.show.coach&&Viewer.counterPath();
  if(C){ const color=hexc(C.col), z=(C.z??pa.z)+3; const pts=C.pts.map(q=>new THREE.Vector3(q[0],q[1],z)); const r=ego?0.9:1.8;
    arrowGroup.add(C.sharp?sharpDashes(pts,color,r):dashes(pts,color,r)); const e=pts[pts.length-1], dir=e.clone().sub(pts[pts.length-2]); arrowGroup.add(head(e,dir,color,ego?7:10));
    st.alabels.push({x:e.x,y:e.y,z:e.z+14,text:C.label,col:C.col}); }
  // short arrow at his side: the way he strafes (as seen from you), at waist height; longer = longer strafe
  if(!V.show.arrows||cue) return;
  const S=Viewer.strafe(V.b,V.a,V.t); const sp=S?Math.hypot(S.v.x,S.v.y):0;
  if(S&&S.dir&&sp>40&&ego){ const L=Viewer.dlevel(V.b); st.glyph={p:pb, v:S.v, secs:S.secs, col:L?lvCol(L.level):(TEAM_COL[cols[V.b].team]||'#888')}; }
  else if(S&&S.dir&&sp>40){ const L=Viewer.dlevel(V.b); const color=hexc(L?lvCol(L.level):(TEAM_COL[cols[V.b].team]||'#888')); const ux=S.v.x/sp, uy=S.v.y/sp, len=(ego?14:22)+(ego?44:70)*Math.min(1,S.secs/1.0), z=pb.z+40;
    const a0=new THREE.Vector3(pb.x+ux*30,pb.y+uy*30,z), a1=new THREE.Vector3(pb.x+ux*(30+len),pb.y+uy*(30+len),z); const t=tube([a0,a0.clone().lerp(a1,.5),a1],color,ego?1.4:3.2); if(t) arrowGroup.add(t); arrowGroup.add(head(a1,a1.clone().sub(a0),color,ego?8:16)); }
}

function drawGhost(){
  if(ghostObj){ scene.remove(ghostObj); ghostObj=null; }
  const sp=simPos(); if(!sp) return; if(st.cam==='ego') return;               // in ego view you ARE the ghost
  const d=st.geoms['spy']; if(!d) { modelData('spy').then(()=>render()); return; } const m=new THREE.Mesh(d.geom, new THREE.MeshStandardMaterial({color:hexc(Viewer.OPT_COL[V.sim.technique]), transparent:true, opacity:.6})); m.position.set(sp.x,sp.y,sp.z); m.rotation.z=sp.yaw*Math.PI/180; scene.add(m); ghostObj=m;
}
function pitchOf(col){ const i=Math.round(V.t); const v=Viewer.state.T.pitch[i*V.m+col]; return v===-32768?0:v/100; }

export function update(Vs){
  if(!st.active||!Vs) return; V=Vs; ensureMap();
  let nvis=0; const dt=st.lastT==null?0:(V.t-st.lastT); const dts=(dt>0&&dt<4)?dt*V.bs:0; st.lastT=V.t;     // demo seconds since the last frame (0 when paused, seeking or going back)
  if(viewmodel&&V.meta.cols[V.a]&&viewmodel.userData.team!==V.meta.cols[V.a].team) buildViewmodel();
  V.meta.cols.forEach((c,i)=>{ const p=Viewer.pos(i,V.t); const hb=hitboxFor(i);
    if(!p){ if(!st.meshes[i]&&st.opts.models&&V.meta.events.some(e=>e.t==='death'&&e.v===i&&e.stab&&V.t>=e.b&&(V.t-e.b)*V.bs<2.2)) playerMesh(i, c.cls, c.team);     // jumped straight past his death: build him for the death animation
      const m0=st.meshes[i]; let dp=null; if(m0&&m0.userData.sk&&st.opts.models) dp=deathPose(m0.userData.sk, i);
      if(dp){ m0.visible=true; m0.position.set(dp.x,dp.y,dp.z); m0.rotation.z=dp.yaw*Math.PI/180; } else if(m0) m0.visible=false; hb.visible=false; ringFor(i,null); st.last[i]=null; return; }
    p.pitch=pitchOf(i);
    const m=playerMesh(i,p.cls,c.team); const hidden = (st.cam==='ego'&&i===egoIdx()&&!V.sim);
    m.visible = st.opts.models && !hidden; m.position.set(p.x,p.y,p.z); m.rotation.z=p.yaw*Math.PI/180; applyRole(m,i,c.team); ringFor(i,hidden?null:roleOf(i),p);
    const sb=Viewer.st?Viewer.st(i,V.t):null; const cloaked=sb!=null&&(sb&40);       // cloaked or Dead Ringer fake death: draw see-through (in the game he is invisible)
    m.traverse(o=>{ if(o.material){ const faded = (V.sim && i===V.a) || cloaked; o.material.transparent=faded; o.material.opacity=(V.sim&&i===V.a)?.25:(cloaked?.18:1); } });

    if(m.userData.sk){ if(!animPose(m.userData.sk, i, p)) pose(m.userData.sk, p, velOf(i,V.t), dts); attachWeapon(m, m.userData.sk, i); if(m.visible) nvis++; }
    st.last[i]={x:p.x,y:p.y};
    // hull: axis-aligned 48 x 48 x 82 (the engine's player hull never rotates); amber line = view direction
    hb.visible = st.opts.hitbox && !hidden; hb.position.set(p.x,p.y,p.z); hb.userData.ray.rotation.set(0,-p.pitch*Math.PI/180*0,p.yaw*Math.PI/180); hb.userData.ray.rotation.order='ZYX'; hb.userData.ray.rotation.z=p.yaw*Math.PI/180; hb.userData.ray.position.set(0,0,0);
    hb.userData.box.material.color.set(c.team===2?0xb8383b:0x2f6fe0); if(i===V.a||i===V.b) hb.userData.box.material.color.set(roleOf(i)||0xe0a000); });
  st.nvis=nvis;
  const ak=[V.t,V.a,V.b,V.show.arrows,V.show.coach,st.cam,Object.keys(V.dlv||{}).length,V.mi,V.sim&&V.sim.technique,V.playing,V.cueRevision,V.coaching?.plan?.block,V.coaching?.plan?.move].join('|'); if(ak!==st.arrowKey){ st.arrowKey=ak; drawArrows(); }
  drawGhost(); vmPose();
  let ok=true; if(st.cam==='ego'){ ok=setEgo(); if(!ok){ setOrbitTarget(!st._noego); st._noego=true; } } else { setOrbitTarget(false); }
  const A=V.meta.cols[V.a];
  const notes=[]; if(!st.mapOk) notes.push(st.mapState); else if(mapObj&&mapObj.userData.estimated) notes.push(`estimated map (no .bsp file): floors from where players stood in ${mapObj.userData.demos} demos, walls where nobody went`); if(st.cam==='ego'&&!ok) notes.push(A.name+' is not alive here — free camera'); if(st.err) notes.push(st.err);
  hud.textContent=notes.join(' · '); hud.style.display=notes.length?'block':'none';
  resize(); render();
}

export function setActive(Vs, on, container){
  if(on){ init(container); if(container&&canvas.parentElement!==container){ for(const el of [canvas, labels, hud, st.panel]) if(el) container.appendChild(el); st.observer.disconnect(); st.observer.observe(container); }   // another demo was opened: the viewer built a new container
    st.active=true; V=Vs; canvas.style.display='block'; labels.style.display=st.opts.names?'block':'none'; if(!st._first){ st._first=true; setOrbitTarget(true); } applyOpts(); setCam(); buildViewmodel(); update(V); }
  else if(st.ready){ st.active=false; canvas.style.display='none'; labels.style.display='none'; hud.style.display='none'; }

}
window.Viewer3D = { _dbg:()=>({st, vmScene, vmCam, viewmodel, THREE, camera, mapObj, controls, wall:()=>({want:wantOff&&wantOff.length(), hitD})}), stats:()=>({players:st.nvis, mapOk:st.mapOk, mapState:st.mapState, cam:st.cam, err:st.err||null}), update, setActive, setCamera:(c)=>{ applyCamValue(c); if(st.ready){ setCam(); update(V);} } };

addEventListener('storage',e=>{ if(e.key!==VIEW_KEY||!st.ready) return; const P=viewPrefs(); Object.assign(st.opts,{map:P.map,models:P.models,hitbox:P.hitbox,viewmodel:P.viewmodel}); applyOpts();
  if(P.cam!==camValue()&&reviewScene){ applyCamValue(P.cam); setCam(); }
  st.arrowKey=''; if(V) update(V); render(); });
