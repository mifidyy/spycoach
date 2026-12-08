// Circle-strafing study: the tutorial's claims, tested.
const Cstrafe = (() => {
  async function render(root){
    root.innerHTML=''; const tb0 = await api('textbook').catch(()=>null); const j = await api('cstrafe');
    if(tb0&&tb0.cells) root.append(textbookCard(tb0));
    if(!j.meta){ root.append(h('p',{},'Run python -m cstrafe.claims first.')); return; }
    const m=j.meta;
    root.append(h('h1',{},'Circle strafing — what the demos say'), h('p',{class:'sub'},`The five-part circle-strafing tutorial series makes specific claims. Each one is turned into a measurement on ${m.n_swings.toLocaleString()} real knife swings (hits and misses) from ${m.n_demos} demos: the spy's side uses his real keys, the victim's keys are decoded from his movement. The author gives no numbers, so thresholds are ours and are swept where they matter. Everything is observational — both players react to each other. Range is controlled in every difference.`));
    // level x stab type matrix (from C10b)
    const c10b=j.claims.find(c=>c.id==='C10b');
    const lv=m.level_stab_rate; const LVT=Object.fromEntries(['0','1','3','4','4.1','mixed'].map(k=>[k,(LV[k]?LV[k].name+' · '+LV[k].move:k)]));      // the one definition (common.js)
    const mx = h('div',{class:'card',style:'margin-bottom:14px'}, h('h3',{},'Backstab rate by his level and your stab type'), h('div',{class:'legend',style:'margin-bottom:6px'},'Level = how the victim moved in the 1.5 s before the swing, by the same rule as the fights and the viewer (v4); stab type = what your own keys did (matador, circle, glue, backpedal). Bold cell = the stab the tutorial prescribes for that level. Cells with n < 15 are hidden.'));
    const tab=h('table',{}); const types=['matador','circle','glue','backpedal','other']; tab.append(h('thead',{},h('tr',{},h('th',{},'victim level'),h('th',{class:'num'},'share of swings'),types.map(t=>h('th',{class:'num'},t)),h('th',{class:'num'},'all'))));
    const tb=h('tbody'); for(const L of ['0','1','3','4','4.1']){ tb.append(h('tr',{},h('td',{},LVT[L]),h('td',{class:'num'},pc(m.level_share[L]||0,0)),types.map(t=>{const r=(c10b.table||[]).find(x=>x.level===L&&x.stab_type===t);return h('td',{class:'num',style:r&&r.prescribed?'font-weight:700':''},r?pc(r.rate,1)+' ':'', r?h('span',{class:'mute'},'n'+r.n):'');}),h('td',{class:'num'},pc(lv[L]||0,1)))); }
    tab.append(tb); mx.append(tab); root.append(mx);
    for(const c of j.claims.filter(c=>c.id!=='C10b' || true)){
      const el=h('div',{class:'card claim'}, h('div',{class:'row'}, h('span',{class:'mono mute'},c.id), h('h2',{style:'margin:0'},c.title), h('span',{class:'chip '+c.verdict.split(' ')[0],style:'margin-left:auto'},c.verdict)));
      if(c.quote) el.append(h('blockquote',{},'“'+c.quote+'” — part '+c.source.replace('P','')));
      el.append(h('p',{style:'margin:6px 0'},c.why));
      if(c.how) el.append(h('div',{class:'legend',style:'margin-bottom:6px'},'How measured: '+c.how));
      const tbl=(c.table||[]).filter(r=>r.rate!=null&&!r.level);
      for(const r of tbl){ const isPct = r.rate<=1.0001 && !/speed|velocity|angle|u\/s|deg/.test(r.label); el.append(isPct?barRow(r.label,r.rate,r.lo,r.hi,r.n,Math.max(.15,...tbl.filter(x=>x.rate<=1).map(x=>x.hi||x.rate))):h('div',{class:'row mono',style:'margin:2px 0'},h('div',{style:'width:290px;font-family:inherit'},r.label),h('b',{},r.rate),h('span',{class:'mute'},'  n='+r.n))); }
      if(c.sweep&&c.sweep.length) el.append(h('div',{class:'legend',style:'margin-top:6px'},'Sensitivity to our thresholds: '+c.sweep.map(s=>Object.entries(s).map(([k,v])=>k.replace(/_/g,' ')+' '+(typeof v==='number'?(+v).toFixed(3):v)).join(', ')).join('  |  ')));
      if(c.examples&&c.examples.length) el.append(h('div',{style:'margin-top:8px'},h('span',{class:'legend'},'Watch: '), c.examples.map((e,i)=>h('button',{class:'ex',onclick:()=>openViewer(e.stem,{at:Math.max(0,e.block-35),a:e.col,vs:e.target})},(e.result==='stab'?'★ stab ':e.result==='hit'?'hit ':'miss ')+e.range+' u'))));
      root.append(el);
    }
    termify(root);
  }

  // Textbook check (cstrafe/textbook.py): a simulated player who moves EXACTLY like one level of the tutorial, against a simulated you who goes for the stab;
  // the real detector then labels him. Shows where the detector is right and where it is fooled.
  const TB_NAME={'0':'0/2 (W/S)','1':'1','1i':'1 inside','3':'3','3j':'3 juking','4':'4','4.1':'4.1','4.2':'4.2','4.3':'4.3 (open)'};
  const TB_STYLE={circle:'you circle strafe, closing in', wide:'you take a wide circle', alternate:'you strafe left-right'};
  function tbPath(ex){ const W=150, H=150, pts=[...ex.a,...ex.b]; const xs=pts.map(p=>p[0]), ys=pts.map(p=>p[1]); const x0=Math.min(...xs), x1=Math.max(...xs), y0=Math.min(...ys), y1=Math.max(...ys);
    const s=Math.min((W-10)/Math.max(1,x1-x0),(H-10)/Math.max(1,y1-y0)), X=x=>5+(x-x0)*s, Y=y=>H-5-(y-y0)*s;
    const line=(P,c,w)=>`<polyline fill="none" stroke="${c}" stroke-width="${w}" stroke-linejoin="round" points="${P.map(p=>X(p[0]).toFixed(1)+','+Y(p[1]).toFixed(1)).join(' ')}"/>`;
    const dot=(p,c)=>`<circle cx="${X(p[0]).toFixed(1)}" cy="${Y(p[1]).toFixed(1)}" r="3" fill="${c}"/>`;
    return h('div',{html:`<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" style="background:var(--card2,#f5f6f8);border-radius:6px">${line(ex.b,'#2f6fe0',1.4)}${line(ex.a,'#d64545',1.8)}${dot(ex.b[ex.b.length-1],'#2f6fe0')}${dot(ex.a[ex.a.length-1],'#d64545')}</svg>`}); }
  function textbookCard(T){
    const card=h('div',{class:'card',style:'margin-bottom:14px'}, h('h2',{style:'margin-top:0'},'Textbook check: does the app recognise a textbook level?'),
      h('p',{class:'legend'},`A simulated player moves exactly like one level from the tutorial (TF2 ground movement, 0.12–0.3 s reaction, spy / scout / heavy speed) against a simulated you who goes for the stab in three ways. The app's real level detector then judges him, 8 fights each time. Red = him, blue = you (12 s, one example each). The count is how many of the 9 set-ups (3 reaction times × 3 speeds) gave the right label. Simulation only: this checks the detector against the tutorial's definitions, not against real players.`));
    const styles=['circle','wide','alternate'], levels=Object.keys(TB_NAME);
    const tab=h('table',{}); tab.append(h('thead',{},h('tr',{},h('th',{},''),h('th',{},'his level'),h('th',{},'app says (most common)'),styles.map(s=>h('th',{class:'num',title:TB_STYLE[s]},TB_STYLE[s])))));
    const tb=h('tbody');
    for(const L of levels){ const cs=T.cells.filter(c=>c.level===L); if(!cs.length) continue; const ex=T.examples&&T.examples[L];
      const lab={}; cs.forEach(c=>{ lab[c.label||'none']=(lab[c.label||'none']||0)+1; }); const top=Object.entries(lab).sort((a,b)=>b[1]-a[1])[0];
      tb.append(h('tr',{}, h('td',{},ex?tbPath(ex):''), h('td',{},h('b',{},'level '+TB_NAME[L]), h('div',{class:'legend'},'expected label: '+T.expect_label[L])),
        h('td',{}, top[0]==='none'?'no level':('level '+top[0]), h('span',{class:'mute'},` (${top[1]}/${cs.length})`)),
        styles.map(s=>{ const c=cs.filter(x=>x.style===s), ok=c.filter(x=>x.ok_label).length; const r=c.length?ok/c.length:0; return h('td',{class:'num',style:`font-weight:600;color:${r>=0.8?'#1d8a5a':r>=0.4?'#b7791f':'#d64545'}`},`${ok}/${c.length}`); }))); }
    tab.append(tb); card.append(tab);
    card.append(h('ul',{class:'legend',style:'margin:8px 0 0 16px'},
      h('li',{},'Level 1, 3 juking, 4 and 4.2 come out right almost always. Level 3 is only seen when you hold a strafe: if you strafe left-right at about his rhythm, his direction changes look like answers to yours (the tutorial: try a stab and watch him).'),
      h('li',{},'Against a wide circle, turning the strafe counts as his own direction changes, so a 1 inside reads as 3/1 inside.'),
      h('li',{},'A W/S player you circle fast at close range slides sideways from momentum and can read as level 4. 4.1 is often called plain 4: his back-offs are short.'),
      h('li',{},'4.3 (cutting the inside of your curve) only shows when you take your circle wide, and a juking level 3 also cuts sometimes: treat 4.3 as a hint, not a verdict.')));
    return card; }
  return {render};
})();
