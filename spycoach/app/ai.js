// AI: viewer overlay (prediction + advice for the selected pair at the current moment) and the results tab.
const AIOverlay = (() => {
  let on = false, data = null, key = '', busy = false, err = '';
  const KEYS = {W:[1,0],S:[-1,0],A:[0,-1],D:[0,1],WA:[1,-1],WD:[1,1],SA:[-1,-1],SD:[-1,1],none:[0,0]};
  async function fetchNow(V){
    if(!on||!V||V.a==null||V.b==null||busy) return;
    const b=Math.round(V.t), k=V.stem+'/'+V.a+'/'+V.b+'/'+b; if(k===key) return; key=k; busy=true; err='';
    try{ data = await api('ai/'+encodeURIComponent(V.stem)+'/'+V.a+'/'+V.b+'/'+b); }catch(e){ data=null; err='needs 1 s of both players alive and visible'; }
    busy=false; paintPanel(); Viewer.redraw();
  }
  function paintPanel(){
    const el=$('#aibody'); if(!el) return; el.innerHTML='';
    if(!on){ el.append(h('div',{class:'legend'},'Off. Turn on to see, for the selected pair at this moment: where B will be (with uncertainty), whether you will be behind his shoulder line, who is likely to kill whom in the next second, and the planner\'s ranking of your next move.')); return; }
    if(err){ el.append(h('div',{class:'legend'},err)); return; }
    if(!data){ el.append(h('div',{class:'legend'},'…')); return; }
    const v=data.value, bar=(l,p,c)=>h('div',{class:'row',style:'margin:2px 0'},h('div',{style:'width:150px;font-size:12px'},l),h('div',{class:'bar grow'},h('i',{style:`width:${Math.min(100,p*100*4)}%;background:${c}`})),h('div',{class:'mono',style:'width:46px;text-align:right'},pc(p,1)));
    el.append(h('div',{class:'legend'},'next second · bar scaled ×4'), bar('A kills B',v.a_kills_b,'#2f6fe0'), bar('B kills A',v.b_kills_a,'#d64545'), bar('A backstabs B',v.a_stabs_b,'#2f6fe0'), bar('B backstabs A',v.b_stabs_a,'#d64545'),
      h('div',{class:'legend',style:'margin-top:6px'},'A will be behind B\'s shoulder line: +0.24 s '+pc(data.rear.h024,0)+' · +0.48 s '+pc(data.rear.h048,0)),
      h('div',{class:'legend',style:'margin-top:6px'},'B\'s predicted position (±1σ): '+data.pred.map(p=>`+${p.h}s ±${p.sd.toFixed(0)}u`).join(' · ')),
      h('div',{class:'legend',style:'margin-top:6px'},'learned prior for A (what players like him do here): '+data.policy.map(p=>p[0]+' '+pc(p[1],0)).join(' · ')));
    const t=h('table',{style:'margin-top:6px'},h('thead',{},h('tr',{},h('th',{},'planner: your next 0.2 s'),h('th',{class:'num'},'score'))));
    const tb=h('tbody'); data.plan.slice(0,5).forEach((p,i)=>tb.append(h('tr',{},h('td',{style:i===0?'font-weight:700':''},p.keys),h('td',{class:'num'},p.score.toFixed(2))))); t.append(tb); el.append(t);
    el.append(h('div',{class:'legend',style:'margin-top:6px'},data.note+(data.known.a&&data.known.b?'':' · at least one player is not in the identity table (generic fallback)')));
  }
  const overlay = {
    panel(ov, V){ if(!on && (location.hash.split('?')[1]||'').includes('ai=1')){ on=true; setTimeout(()=>fetchNow(V),50); } ov.append(h('h3',{style:'margin-top:12px'},'AI advisor'), h('label',{class:'row mute',style:'margin-bottom:6px'},h('input',{type:'checkbox',checked:on,onchange:e=>{on=e.target.checked;key='';paintPanel();fetchNow(V);Viewer.redraw();}}),'predict B and rank A\'s next move at this moment'), h('div',{id:'aibody'})); paintPanel(); },
    onPause(V){ fetchNow(V); },
    draw(ctx,V,tf,tx,ty){
      if(!on||!data||data.a!==V.a||data.b!==V.b) return;
      const faded = Math.abs(data.block-V.t)>2;
      ctx.save(); ctx.globalAlpha = faded?0.25:1;
      // predicted path of B
      ctx.strokeStyle='#d64545'; ctx.fillStyle='rgba(214,69,69,.12)'; ctx.lineWidth=2;
      const pb = V.state ? null : null;
      ctx.beginPath(); data.pred.forEach((p,i)=>{ const x=tx(p.x),y=ty(p.y); i?ctx.lineTo(x,y):ctx.moveTo(x,y); }); ctx.stroke();
      data.pred.forEach((p,i)=>{ const x=tx(p.x),y=ty(p.y); ctx.beginPath(); ctx.arc(x,y,Math.max(4,Math.min(p.sd,300)*V.sx),0,7); ctx.fill(); ctx.stroke(); const a=-p.yaw*Math.PI/180; ctx.beginPath(); ctx.moveTo(x,y); ctx.lineTo(x+Math.cos(a)*26,y+Math.sin(a)*26); ctx.stroke(); ctx.fillStyle='#d64545'; ctx.font='11px sans-serif'; ctx.fillText('+'+p.h+'s',x+6,y-6); ctx.fillStyle='rgba(214,69,69,.12)'; });
      // A's ranked manoeuvres as arrows from A (in A's view frame)
      const pa = V.meta.cols[V.a]; const i0=Math.floor(V.t); const ax=V.T.x[i0*V.m+V.a], ay=V.T.y[i0*V.m+V.a], yw=V.T.yaw[i0*V.m+V.a]/50*Math.PI/180;
      if(ax!==-32768){ const X=tx(ax), Y=ty(ay); data.plan.slice(0,3).forEach((p,k)=>{ const f=p.f,s=p.s; if(!f&&!s) return; const dx=f*Math.cos(yw)+s*Math.sin(yw), dy=f*Math.sin(yw)-s*Math.cos(yw); const L=(150-30*k)*V.sx+30; ctx.strokeStyle=k===0?'#1d8a5a':'rgba(29,138,90,.45)'; ctx.fillStyle=ctx.strokeStyle; ctx.lineWidth=k===0?4:2.5;
        const ex=X+dx*L, ey=Y-dy*L; ctx.beginPath(); ctx.moveTo(X,Y); ctx.lineTo(ex,ey); ctx.stroke(); const ang=Math.atan2(-(dy),dx); ctx.beginPath(); ctx.moveTo(ex,ey); ctx.lineTo(ex-10*Math.cos(ang-.4),ey-10*Math.sin(ang-.4)); ctx.lineTo(ex-10*Math.cos(ang+.4),ey-10*Math.sin(ang+.4)); ctx.fill(); ctx.font='bold 12px sans-serif'; ctx.fillText(p.keys,ex+6,ey-4); }); }
      ctx.restore();
    }
  };
  Viewer.overlays.push(overlay);
  return overlay;
})();

const AI = (() => {
  async function render(root){
    root.innerHTML=''; const j = await api('aiinfo');
    root.append(h('h1',{},'AI — prediction, value, planner'), h('p',{class:'sub'},'A GRU over the last second of a pair of players (positions, views, keys) with a learned identity embedding per player. One network, four jobs: predict where the opponent will be and which way he will face, estimate who kills whom in the next second, act as a policy (the movement style of a player), and — rolled forward with exact SDK movement — drive a planner. Everything is evaluated on held-out demos and on players never seen in training. Turn on the AI advisor inside the Viewer to see it on any moment of any demo.'));
    if(j.v3&&j.v3.manager&&j.v3.control&&j.v3.worker){ const V3=j.v3, sec3=(t,...k)=>root.append(h('div',{class:'card',style:'margin-bottom:12px'},h('h3',{},t),...k));
      root.append(h('h2',{style:'margin-top:8px'},'Bot v3 (2026-11-26) — simulation only'), h('p',{class:'sub'},'Rebuilt after the review: trained only on spy-vs-spy 1v1 fights, knife swings only (the parser now reads the active weapon: 33 % of the old "swings" were gun or sapper presses), duels start at real fight spots with the map\'s walls. Everything below is measured in the simulator, never in the real game.'));
      const W=V3.worker.test.delay5;
      sec3('1. Imitating real spies (held-out demos)', h('table',{},h('thead',{},h('tr',{},h('th',{},''),h('th',{class:'num'},'model'),h('th',{class:'num'},'"repeat the last key"'))), h('tbody',{},
        h('tr',{},h('td',{},'next key, all spies · n='+W.n.toLocaleString()),h('td',{class:'num'},h('b',{},pc(W.key_acc,1))),h('td',{class:'num'},pc(W.key_acc_repeat_last,1))),
        h('tr',{},h('td',{},'next key, real keys (recorded players) · n='+W.n_real.toLocaleString()),h('td',{class:'num'},h('b',{},pc(W.key_acc_real,1))),h('td',{class:'num'},pc(W.key_acc_real_repeat_last,1))),
        h('tr',{},h('td',{},'knife swing now? (AUC, real keys, knife ready) · n='+W.swing_n.toLocaleString()),h('td',{class:'num'},h('b',{},W.swing_auc.toFixed(3))),h('td',{class:'num'},'–')))));
      const C=V3.control, C0=V3.eval&&V3.eval.control?V3.eval.control.results:{};
      const ct=h('table',{},h('thead',{},h('tr',{},h('th',{},'bot told to play'),h('th',{class:'num'},'imitation only'),h('th',{class:'num'},'with the level adapter'),h('th',{class:'num'},'real spies: top 5 %'),h('th',{class:'num'},'real spies: most consistent'))));
      const cb=h('tbody'); for(const [k,v] of Object.entries(C.control)){ const r=C.real_reference[k]; cb.append(h('tr',{},h('td',{},lvChip(k)),h('td',{class:'num'},C0[k]?pc(C0[k].share_as_token,0):'–'),h('td',{class:'num'},h('b',{style:v.share_as_token>=r.p95?'color:#1d8a5a':''},pc(v.share_as_token,0))),h('td',{class:'num'},pc(r.p95,0)),h('td',{class:'num'},pc(r.max,0)))); } ct.append(cb);
      sec3('2. Can you tell the bot which level to play?', h('p',{style:'margin:0 0 6px'},'Share of 1.5 s windows in which the bot\'s movement shows the level it was told to play, read by the same detector as for real players. Imitation alone hardly listens to the token, so a small adapter was trained with RL (staying close to the human moves) to follow it. No real spy shows one level in more than about half of his windows, so the bar is the top 5 % of real spies, not 60 %.'), ct);
      const M=V3.manager.eval; const mt=h('table',{},h('thead',{},h('tr',{},h('th',{},'bot plays'),h('th',{class:'num'},'wins'),h('th',{class:'num'},'draws'),h('th',{class:'num'},'losses'),h('th',{class:'num'},'wins − losses'))));
      const mb=h('tbody'); for(const [k,v] of Object.entries(M)){ if(k==='choice_by_opponent_level') continue; const nm={'manager':'manager (sampled)','manager greedy':'manager (best choice)','always habit':'always plain imitation'}[k]||k; mb.append(h('tr',{},h('td',{},nm.startsWith('always ')&&k!=='always habit'?h('span',{},'always ',lvChip(k.slice(7))):nm),h('td',{class:'num'},pc(v.win,1)+' ',h('span',{class:'mute'},`(${pc(v.ci.win[0],0)}–${pc(v.ci.win[1],0)})`)),h('td',{class:'num'},pc(v.draw,0)),h('td',{class:'num'},pc(v.loss,1)+' ',h('span',{class:'mute'},`(${pc(v.ci.loss[0],0)}–${pc(v.ci.loss[1],0)})`)),h('td',{class:'num'},h('b',{style:(v.win-v.loss)>0?'color:#1d8a5a':'color:#d64545'},((v.win-v.loss)>=0?'+':'')+pc(v.win-v.loss,1))))); } mt.append(mb);
      const ch=M.choice_by_opponent_level||{}; const lvs=Object.keys(ch);
      sec3('3. Duels against unseen opponents (2,048 duels of 15 s each, 95 % intervals)', h('p',{style:'margin:0 0 6px'},'The manager picks a movement every 0.5 s. It is the only policy that wins more than it loses, but mostly by not dying: three quarters of its duels end without a kill. "Always 4" (going around him, i.e. circle-strafing) wins the most duels but also loses the most. The manager\'s choices barely depend on the opponent\'s level ('+lvs.map(l=>'vs '+l+': '+pc(ch[l]['4']+ch[l]['4.1'],0)+' going around').join(', ')+'), so it has not learned a counter per level.'), mt);
      const R=V3.eval&&V3.eval.realism; if(R){ sec3('4. Is the simulator realistic? Not yet (gate failed)', h('p',{style:'margin:0'},`Bot clones against each other: ${R.sim_clone_vs_clone.stabs_per_contact_min.toFixed(1)} backstabs per minute within 400 u, real spy duels ${R.real.stabs_per_contact_min.toFixed(1)} (the real count is approximate); knife swings ${R.sim_clone_vs_clone.swings_per_s.toFixed(2)}/s vs ${R.real.swings_per_s.toFixed(2)}/s real. Stabs come too easily in the simulator (flat floor, no hit-registration noise beyond lag compensation), so the win numbers above overstate how well any of this would do in the real game.`)); }
      root.append(h('h2',{style:'margin-top:20px'},'Older models (v2)'));
    }
    if(!j.eval){ root.append(h('div',{class:'card'},'Not evaluated yet: run python -m ai.report')); return; }
    const E=j.eval, sec=(t,...k)=>root.append(h('div',{class:'card',style:'margin-bottom:12px'},h('h3',{},t),...k));
    // predictor
    const hs=['h0.24','h0.48','h0.96']; const tab=h('table',{},h('thead',{},h('tr',{},h('th',{},'Opponent position error (median, units)'),hs.map(x=>h('th',{class:'num'},'+'+x.slice(1)+' s')))));
    const tb=h('tbody'); for(const [nm,k] of [['All pairs (held-out demos)','all'],['Spy vs spy','spy_vs_spy'],['Players never seen in training','unseen_players'],['Opponent = reference player','b_is_ref'],['Opponent = recorder','b_is_pov']]){ const s=E[k]; if(!s) continue;
      tb.append(h('tr',{},h('td',{},nm+' · n='+s.n.toLocaleString()),hs.map(x=>h('td',{class:'num'},h('b',{},s[x].pos_model.toFixed(0)),h('span',{class:'mute'},`  vs ${s[x].pos_const_vel.toFixed(0)} const. velocity · ${s[x].pos_stay.toFixed(0)} standing`))))); }
    tab.append(tb);
    sec('Where will he be? Held-out demos, model vs simple baselines', tab, h('div',{class:'legend',style:'margin-top:6px'},'Facing error at +0.48 s (all pairs): model '+E.all['h0.48'].face_model.toFixed(0)+'° vs '+E.all['h0.48'].face_last.toFixed(0)+'° for "keeps looking the same way"; spy vs spy '+E.spy_vs_spy['h0.48'].face_model.toFixed(0)+'° vs '+E.spy_vs_spy['h0.48'].face_last.toFixed(0)+'°. Uncertainty: the model\'s 50 % interval holds '+pc(E.uncertainty['h0.48'].cover50,0)+' of outcomes and its 90 % interval '+pc(E.uncertainty['h0.48'].cover90,0)+' (tails are heavier than a Gaussian). The reference player is the hardest opponent to predict, as the earlier study found.'));
    // rear + value
    const rt=h('table',{},h('thead',{},h('tr',{},h('th',{},'Will the spy be behind his shoulder line (AUC)'),h('th',{class:'num'},'model'),h('th',{class:'num'},'keeps facing the same way'))));
    const rb=h('tbody'); for(const [k,v] of Object.entries(E.rear_exposure)) rb.append(h('tr',{},h('td',{},k.replace('h','+').replace('_within150u',' s, within 150 u').replace(/^(\+[0-9.]+)$/,'$1 s')+' · base rate '+pc(v.base_rate,0)),h('td',{class:'num'},h('b',{},v.auc_model.toFixed(3))),h('td',{class:'num'},v.auc_persistence.toFixed(3)))); rt.append(rb);
    const vt=h('table',{style:'margin-top:10px'},h('thead',{},h('tr',{},h('th',{},'Who kills whom in the next second (AUC)'),h('th',{class:'num'},'model'),h('th',{class:'num'},'range + angle logistic'),h('th',{class:'num'},'base rate'))));
    const vb=h('tbody'); const VN={a_kills_b:'A kills B',b_kills_a:'B kills A',a_stabs_b:'A backstabs B',b_stabs_a:'B backstabs A'}; for(const [k,v] of Object.entries(E.value)) vb.append(h('tr',{},h('td',{},VN[k]),h('td',{class:'num'},h('b',{},v.auc_model.toFixed(3))),h('td',{class:'num'},v.auc_logistic_range_angle.toFixed(3)),h('td',{class:'num'},pc(v.base_rate,2)))); vt.append(vb);
    sec('Geometry and value', rt, vt);
    const P=E.policy; sec('Policy (what a player does next)', h('p',{style:'margin:0'},`Key combination accuracy ${pc(P.key_acc_model,1)} against ${pc(P.key_acc_repeat_last,1)} for "repeat the last key" — at the key level there is almost nothing beyond persistence (the earlier study found the same: key-level advice has no signal). Attack decision AUC for the two recorders: ${P.attack_auc_recorders?P.attack_auc_recorders.toFixed(2):'–'} (recorder ${P.attack_auc_pov?P.attack_auc_pov.toFixed(2):'–'}, reference ${P.attack_auc_ref?P.attack_auc_ref.toFixed(2):'–'}). The policy matters for what it does when rolled forward, below.`));
    
    if(j.bot){
      const B=j.bot, G2=j.gate2; const sec2=(t,...k)=>root.append(h('div',{class:'card',style:'margin-bottom:12px'},h('h3',{},t),...k));
      root.append(h('h1',{style:'margin-top:24px'},'The bot (simulation)'), h('p',{class:'sub'},'A learned bot meant to become a Source-mod plugin later. It is limited like a human: it sees its opponent 0.18 s late, its view turns at most 600°/s with noise, the server rewinds the victim by ping + 0.1 s as in the real game, and it decides to swing itself (no geometry rule). A worker policy trained on real demos (conditioned on a level token and a player identity) does the moving, aiming and swinging; a manager, trained with PPO against clones of 120 players, picks which level to play every 0.5 s. Baiting is not scripted and, in this first version, not learned either (see below). Watch its duels in the Library under Bot runs.'));
      if(G2){ const r=G2.real, s=G2.sim.default; sec2('Realism gate (partial)', h('p',{style:'margin:0 0 6px'},`Clones of the same worker fight at ${(s.kills_per_contact_min).toFixed(1)} kills per contact-minute against ${r.kills_per_contact_min.toFixed(1)} for real spies (${pc(s.kills_per_contact_min/r.kills_per_contact_min,0)} as lethal). View turning per block: median ${s.yaw_turn_p50.toFixed(1)}° vs ${r.yaw_turn_p50.toFixed(1)}° real, 90th percentile ${s.yaw_turn_p90.toFixed(0)}° vs ${r.yaw_turn_p90.toFixed(0)}°; aim error to the true bearing within 200 u: ${s.aim_err_p50.toFixed(0)}° vs ${r.aim_err_p50.toFixed(0)}°.`), h('div',{class:'legend'},'So the opponents are plausible in movement and aim but only about 40–50 % as lethal as real spies (a shorter 0.18 s delay gives 50 %): win rates against them say little about real players.')); }
      const t=h('table',{},h('thead',{},h('tr',{},h('th',{},'Bot plays'),h('th',{class:'num'},'vs unseen opponents'),h('th',{class:'num'},'wins–losses–draws'),h('th',{class:'num'},'vs training opponents'))));
      const tb=h('tbody'); const byc={}; for(const r of B.conditions){ (byc[r.condition]=byc[r.condition]||{})[r.opponents]=r; }
      for(const [c,v] of Object.entries(byc)){ const te=v.test, tr=v.train; tb.append(h('tr',{},h('td',{style:c==='learned manager'?'font-weight:700':''},c),h('td',{class:'num'},te&&te.share!=null?pc(te.share,0)+' '+te.ci.map(x=>pc(x,0)).join('–'):'–'),h('td',{class:'num'},te?`${te.win}–${te.loss}–${te.draw}`:''),h('td',{class:'num'},tr&&tr.share!=null?pc(tr.share,0):'–'))); } t.append(tb);
      sec2('Learned manager vs fixed levels (share of decisive duels, SIM)', t, h('div',{class:'legend',style:'margin-top:6px'},'Fixed level = the worker always plays that level; habit = the worker alone. 50 % = equal. Opponents are clones of players the manager never trained against; 15 s duels, so many end without a kill.'));
      if(B.bait){ const b=B.bait; sec2('Does it bait? (switching signature)', h('p',{style:'margin:0 0 6px'},`The manager changes level on ${pc(b.switch_rate_per_step,0)} of its decisions. Before its kills it switched level in the last two decisions ${b.switch_before_kill==null?'–':pc(b.switch_before_kill,0)} of the time, against ${pc(b.switch_baseline,0)} at random moments (lift ${b.lift==null?'–':b.lift.toFixed(2)}×, ${b.kills} kills).`), h('div',{class:'legend'},'Most common switches right before a kill: '+(b.top_switches_before_kills||[]).map(x=>x[0]+' ('+x[1]+')').join(' · ')+'. A lift near 1 means switching is not purposeful.')); }
      const d=h('table',{},h('thead',{},h('tr',{},h('th',{},'Observation delay'),h('th',{class:'num'},'manager'),h('th',{class:'num'},'habit only'))));
      const db=h('tbody'); for(const r of B.difficulty) db.append(h('tr',{},h('td',{},`${r.delay_blocks} blocks (${r.delay_s} s)`),h('td',{class:'num'},r.manager.share==null?'–':pc(r.manager.share,0)),h('td',{class:'num'},r.habit.share==null?'–':pc(r.habit.share,0)))); d.append(db);
      sec2('Difficulty: the bot\'s observation delay', d, h('div',{class:'legend',style:'margin-top:6px'},'A longer delay is a weaker bot. 2–6 blocks = 0.12–0.36 s.'));
      const ab=B.audit_bot, ah=B.audit_human, ac=B.audit_habit; const row=(l,k,f)=>h('tr',{},h('td',{},l),h('td',{class:'num'},ab[k]==null?'–':f(ab[k])),h('td',{class:'num'},ac&&ac[k]!=null?f(ac[k]):'–'),h('td',{class:'num'},ah[k]==null?'–':f(ah[k])));
      const at=h('table',{},h('thead',{},h('tr',{},h('th',{},'Not supernatural: measured'),h('th',{class:'num'},'bot'),h('th',{class:'num'},'worker alone'),h('th',{class:'num'},'real spies'))), h('tbody',{}, row('view turn per block, median (°)','view_turn_p50',v=>v.toFixed(1)), row('view turn per block, 90th pct (°)','view_turn_p90',v=>v.toFixed(0)), row('swings made from in front (< 60°)','swing_from_front',v=>pc(v,0)), row('lead: seconds ahead of an observed moving target','lead_time_s',v=>v.toFixed(2)+' s')));
      sec2('Latency and human limits, measured next to real spies', at, h('div',{class:'legend',style:'margin-top:6px'},'Lead = how far ahead of the delayed bearing the view is placed per unit of the target\'s angular speed (a learned lead, not read from the true position). Real spies: recorders\' real inputs in engaged fights.'));
    }

    if(j.arena){
      const Ar=j.arena, g=Ar.gate;
      sec('Simulated duels — read the limits first', h('p',{style:'margin:0 0 8px'},h('b',{},'Realism gate: failed. '),`In the real demos the recorder takes ${pc(g.real_pov_share_of_kills,0)} of the kills between them and the reference player (CI ${g.real_ci.map(x=>pc(x,0)).join('–')}); the two clones in the simulator split them ${pc(g.sim_pov_share_of_kills,0)} (CI ${g.sim_ci.map(x=>pc(x,0)).join('–')}). Clones are also less lethal than real spies (${j.realism?j.realism.sim_kills.toFixed(1)+' kills per minute of contact against '+j.realism.real_kills.toFixed(1)+' real':''}). So a bot that beats clones is not shown to beat the people they imitate.`),
        h('p',{class:'legend'},'Setting: open circular arena, exact SDK movement, knife reach 90 u, three-dot backstab test, backstab kills, 0.8 s knife cooldown, no latency, player collision. Share = decisive duels won by the first-named agent (draws removed).'));
      const t=h('table',{},h('thead',{},h('tr',{},h('th',{},'Opponent (clone of)'),h('th',{class:'num'},'Planner bot'),h('th',{class:'num'},'Planned movement, policy swings'),h('th',{class:'num'},'Policy movement + exact swing rule'),h('th',{class:'num'},'Policy only'),h('th',{class:'num'},'Draws'))));
      const tb=h('tbody'); for(const r of Ar.vs_opponents) tb.append(h('tr',{},h('td',{},r.opponent),h('td',{class:'num'},h('b',{},pc(r.bot.a_share_decisive,0)),h('span',{class:'mute'},' '+r.bot.a_share_ci.map(x=>pc(x,0)).join('–'))),h('td',{class:'num'},pc(r.planned_policy_swings.a_share_decisive,0)),h('td',{class:'num'},pc(r.policy_rule_swing.a_share_decisive,0)),h('td',{class:'num'},pc(r.policy_only.a_share_decisive,0)),h('td',{class:'num'},pc(r.bot.draws/r.bot.episodes,0)))); t.append(tb);
      sec('Planner vs clones (SIM)', t, h('div',{class:'legend',style:'margin-top:6px'},'Columns separate what helps: exact swing timing (a human cannot know the geometry exactly, with 0.3 s old information) versus better movement choices from planning. An agent equal to its opponent scores about 50 %.'));
    }
  }
  return {render};
})();
