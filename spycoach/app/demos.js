const Library = (() => {
  const PAGE = 24;
  const snapshots = new Map();
  let revision = 0;

  function url(type, id, params = {}) {
    const q = new URLSearchParams();
    for(const [key, value] of Object.entries(params)) if(value!=null&&value!=='') q.set(key,value);
    return '#/library'+(type?'/'+type+'/'+encodeURIComponent(id):'')+(q.size?'?'+q:'');
  }
  const link = (href, ...kids) => h('a',{href},...kids);
  const isBot = stem => /^(sim|tf2bot)_/.test(stem);
  const origin = stem => stem.startsWith('tf2bot_')?'TF2 bot run':isBot(stem)?'Simulation':'Recorded match';
  const time = seconds => Math.floor(seconds/60)+':'+String(Math.floor(seconds%60)).padStart(2,'0');
  const stamp = stem => stem.match(/\d{4}-\d{2}-\d{2}(?:_\d{2}-\d{2}-\d{2})?/)?.[0]?.replace('_',' ')||stem;
  const searchLink = q => url(null,null,{q:q.get('q'),kind:q.get('kind')});
  const filter = (text, href) => h('a',{class:'scope-filter',href,'aria-label':'Remove '+text+' filter'},text,' ×');

  function paged(rows, draw, key) {
    let limit = snapshots.get(key)||PAGE;
    const list = h('ol',{class:'encounter-list'});
    const more = h('button',{type:'button',onclick:()=>{
      const first = limit;
      limit += PAGE;
      snapshots.set(key,limit);
      update();
      list.children[first]?.querySelector('a')?.focus();
    }},'Show more');
    function update(){
      list.replaceChildren(...rows.slice(0,limit).map(row=>h('li',{},draw(row))));
      more.hidden=limit>=rows.length;
    }
    update();
    return h('div',{},list,more);
  }

  function replay(stem, values) {
    const q = new URLSearchParams({...values,from:location.hash});
    return '#/viewer/'+encodeURIComponent(stem)+'?'+q;
  }

  function encounterReplay(row) {
    return replay(row.stem,{a:row.pov,vs:row.subject,at:row.retreat?.[0]??row.s0,
      subjectClass:row.cls,encounter:row.s0,end:row.s1,outcome:row.outcome,...(row.level?{read:row.level}:{})});
  }

  function encounter(row) {
    const won = row.outcome==='won', lost = row.outcome==='lost';
    const outcome = won?'Won':lost?'Lost':'No kill';
    return h('a',{class:'encounter-row',href:encounterReplay(row)},
      h('time',{class:'mono'},time(row.t_s)),
      h('span',{class:'encounter-person'},h('b',{},row.name),
        h('small',{},[CLS[row.cls],row.vs_name?'vs '+row.vs_name:'',row.showDemo?stamp(row.stem):''].filter(Boolean).join(' · '))),
      h('span',{class:'encounter-outcome'+(won?' win':lost?' loss':'')},outcome,
        row.level?h('small',{},lvName(row.level)):null));
  }

  function encounters(rows, {empty='No encounters in this scope.',key=location.hash}={}) {
    return h('section',{class:'card encounter-section',id:'encounters'},
      h('h2',{},'Encounters'),rows.length? h('p',{class:'legend'},rows.length+' shown in this scope') : null,
      rows.length?paged(rows,encounter,key+':encounters'):h('p',{class:'mute'},empty));
  }

  function readBox(title,label,support,rows,details,empty,code) {
    const best = rows.find(r=>r.level&&r.level===code)||rows.find(r=>r.level)||rows[0];
    return h('section',{class:'card scoped-read'},h('h2',{},title),
      label?h('div',{class:'read-summary'},label,support?h('span',{class:'mute'},support):null):
        h('p',{class:'mute'},empty||'No clear movement read in this scope.'),
      best?h('p',{},link(encounterReplay(best),best.level&&best.level===code?'Watch a supporting encounter':'Watch an encounter'),
        ' · ',h('button',{class:'text-action',onclick:()=>$('#encounters')?.scrollIntoView()},'See all encounters')):null,
      details);
  }

  async function search(root,q,version){
    const input = h('input',{type:'search',placeholder:'Search players or demos','aria-label':'Search players or demos',value:q.get('q')||''});
    const kinds = [['','All'],['demos','Demos'],['players','Players'],['bot','Bot runs']];
    const selected = q.get('kind')||'';
    const results = h('div',{class:'library-results','aria-live':'polite'});
    const filterNav = h('nav',{class:'scope-tabs','aria-label':'Library filters'});
    function tabs(){
      filterNav.replaceChildren(...kinds.map(([kind,name])=>h('a',{href:url(null,null,{q:input.value,kind}),
        'aria-current':kind===selected?'page':null},name)));
    }
    const form = h('form',{class:'library-search',onsubmit:e=>{e.preventDefault();clearTimeout(timer);load();}},
      h('div',{class:'search-field'},input),h('button',{class:'pri',type:'button',onclick:()=>Upload.pick()},'Analyse a demo'));
    root.append(h('h1',{},'Library'),form,filterNav);
    if(!selected) root.append(h('details',{class:'card library-lessons'},h('summary',{},'Coaching examples'),
      h('ul',{},Coach.examples.map(entry=>h('li',{},h('a',{href:Coach.exampleURL(entry,url(null,null,{q:q.get('q')}))},entry.title))))));
    root.append(results);
    let request=0, timer;
    function updateQuery(){
      const hash = url(null,null,{q:input.value,kind:selected});
      history.replaceState(history.state,'',hash);
      activeHash=hash;
      tabs();
    }
    async function load(){
      const id = ++request;
      const term = input.value.trim();
      const hash = location.hash;
      results.replaceChildren(h('p',{class:'mute'},'Loading results…'));
      const [demos,players] = await Promise.allSettled([
        selected!=='players'?api('corpus'):[],
        selected==='players'||selected===''?api('players?'+new URLSearchParams({q:term,limit:PAGE}),{}):null
      ]);
      if(version!==revision||id!==request||hash!==location.hash) return;
      results.replaceChildren();
      const base = {q:input.value,kind:selected};
      if(demos.status==='fulfilled'&&selected!=='players'){
        const matches = demos.value.filter(d=>isBot(d.stem)===(selected==='bot')&&
          [d.stem,d.map,d.recorder,d.recorder_cls,d.players].filter(Boolean).join(' ').toLowerCase().includes(term.toLowerCase()))
          .sort((a,b)=>b.stem.localeCompare(a.stem));
        results.append(h('section',{class:'card'},h('h2',{},selected==='bot'?'Bot runs':'Demos'),
          matches.length?paged(matches,d=>h('a',{class:'library-result',href:url('demo',d.stem,base)},
            h('b',{},d.map||d.stem),h('small',{},[stamp(d.stem),d.recorder,selected==='bot'?origin(d.stem):''].filter(Boolean).join(' · '))),hash+':demos'):
            h('p',{class:'mute'},'No matching recordings.')));
      }else if(demos.status==='rejected') results.append(h('p',{role:'status'},'Could not load recordings.'));
      if(players.status==='fulfilled'&&players.value){
        const data=players.value;
        const list=h('ol',{class:'encounter-list'});
        const pageLimit=snapshots.get(hash+':players')||PAGE;
        const append = items => items.forEach(p=>list.append(h('li',{},h('a',{class:'library-result',href:url('player',p.sid,base)},
          h('b',{},p.name),h('small',{},(p.classes||[]).map(c=>c[0]?.toUpperCase()+c.slice(1)).join(' · ')||p.demos+' demos')))));
        append(data.items);
        const more=h('button',{type:'button',hidden:data.total<=list.children.length,onclick:async()=>{
          more.disabled=true;
          const offset=list.children.length;
          try {
            const page = await api('players?'+new URLSearchParams({q:term,limit:PAGE,offset}),{});
            if(id!==request||version!==revision) return;
            append(page.items);
            snapshots.set(hash+':players',list.children.length);
            more.hidden=list.children.length>=page.total||!page.items.length;
            list.children[offset]?.querySelector('a')?.focus();
          } catch { more.textContent='Retry loading players'; }
          finally { more.disabled=false; }
        }},'Show more players');
        results.append(h('section',{class:'card'},h('h2',{},'Players'),
          data.items.length?h('div',{},list,more):h('p',{class:'mute'},'No matching players.')));
        if(pageLimit>PAGE){
          try {
            const rest=await api('players?'+new URLSearchParams({q:term,limit:pageLimit-PAGE,offset:PAGE}),{});
            if(id===request&&version===revision&&list.children.length===PAGE){
              append(rest.items);
              more.hidden=list.children.length>=rest.total;
            }
          } catch { /* The next page is still available through the button. */ }
        }
      }else if(players.status==='rejected') results.append(h('p',{role:'status'},'Could not load players.'));
    }
    input.addEventListener('input',()=>{
      ++request;
      updateQuery();
      clearTimeout(timer);
      timer=setTimeout(load,220);
    });
    tabs();
    await load();
    if(version!==revision||selected==='players'||selected==='bot') return;
    const inbox=await api('inbox',{}).catch(()=>[]);
    if(version!==revision||!root.isConnected) return;
    const waiting=inbox.filter(f=>!f.ingested);
    if(waiting.length) root.append(h('details',{class:'card'},h('summary',{},'Demos awaiting analysis'),
      ...waiting.map(f=>h('div',{class:'scope-actions'},h('span',{},f.file),h('button',{onclick:async e=>{
        const button=e.currentTarget;
        button.disabled=true;
        try {
          const job=await api('ingest/'+encodeURIComponent(f.stem),{method:'POST'});
          if(!job.ok) throw Error(job.error);
          Upload.track(f.stem,f.file);
        } catch { button.disabled=false; button.textContent='Retry analysis'; }
      }},'Analyse')))));
  }

  async function demo(root,stem,q,version){
    const [d,bot]=await Promise.all([api('demolevels/'+encodeURIComponent(stem)),
      isBot(stem)?api('demo/'+encodeURIComponent(stem)):null]);
    if(version!==revision) return;
    const col=q.get('col');
    const classParam=Number(q.get('cls'));
    const cls=CLS[classParam]?classParam:null;
    const base={q:q.get('q'),kind:q.get('kind')};
    const subject=d.roster?.find(p=>String(p.col)===col)||d.players.find(p=>String(p.col)===col);
    const profile=d.players.find(p=>p.col===subject?.col&&p.cls===cls);
    const roster=(d.roster||d.players).slice().sort((a,b)=>Number(b.is_rec)-Number(a.is_rec)||a.name.localeCompare(b.name));
    const rows=d.players.filter(p=>(!subject||p.col===subject.col)&&(!cls||p.cls===cls))
      .flatMap(p=>p.fights.map(f=>({...f,stem,pov:f.b,subject:p.col,name:p.name,cls:p.cls})));
    if(bot&&!rows.length&&bot.cols.length>=2){
      const pov=bot.rec??0, opponent=bot.cols.find(c=>c.i!==pov);
      const player=bot.cols[pov];
      if(!subject||subject.col===opponent.i){
        const end=bot.events.find(e=>e.t==='death'&&[e.a,e.v].includes(pov)&&[e.a,e.v].includes(opponent.i));
        rows.push({stem,pov,subject:opponent.i,name:opponent.name,vs_name:player.name,cls:opponent.cls,
          s0:0,s1:end?.b??bot.n-1,t_s:0,outcome:end?(end.v===pov?'won':'lost'):'none'});
      }
    }
    // Both directed reads may be useful. Keep the recorder's point of view first at a shared time.
    const ordered=rows.sort((a,b)=>a.t_s-b.t_s||Number(b.pov===d.rec)-Number(a.pov===d.rec));
    root.append(link(searchLink(q),'← Library'),h('h1',{},d.map||stem),
      h('p',{class:'mute'},[stamp(stem),d.rec_name?d.rec_name+' · POV':'',origin(stem)].filter(Boolean).join(' · ')),
      h('div',{class:'scope-actions'},
        subject?filter(subject.name,url('demo',stem,{...base,cls})):null,
        cls?filter(CLS[cls],url('demo',stem,{...base,col})):null,
        filter(d.map||stamp(stem),searchLink(q)),link(replay(stem,{}),'Watch full demo'),
        roster.length?h('label',{class:'scope-select'},'Participant',
          h('select',{onchange:e=>{
            const p=roster.find(x=>String(x.col)===e.target.value);
            go(url('demo',stem,{...base,col:p?.col,cls:p?.cls}));
          }},h('option',{value:''},'All participants'),roster.map(p=>h('option',{value:p.col,selected:subject?.col===p.col},p.name)))):null,
        subject?.sid?link(url('player',subject.sid,{...base,cls:cls||subject.cls}),'All demos for this player'):null));
    if(subject){
      const choices=[...new Set(d.players.filter(p=>p.col===subject.col).map(p=>p.cls))];
      if(choices.length>1||cls) root.append(classTabs(choices,cls,c=>url('demo',stem,{...base,col,cls:c}),false));
      const label=profile?.here?.label;
      if(cls) root.append(readBox('This demo · '+CLS[cls],label?h('span',{},labelChip(label),profile.here.state==='unsure'?h('span',{class:'unsure'},' Provisional'):null,
        flagBtn({stem,a:-1,vs:subject.col,b:-1,kind:'demo_player',shown:label.split(' + ')[0].replace('4/4.1','4').replace('1 inside','1i')})):null,
        profile?.here?.voting?profile.here.voting+' supporting encounters':null,ordered,
        profile?.here?.why?.length?h('details',{},h('summary',{},'Movement evidence'),h('ul',{},profile.here.why.map(w=>h('li',{},w.text)))):null,
        ordered.length?'No clear movement read in this demo.':'No '+CLS[cls]+' encounters in this demo.',counterCode(label)));
    }
    root.append(encounters(ordered,{empty:cls?'No '+CLS[cls]+' encounters in this demo.':'No encounters found in this demo.'}));
    if(roster.length) root.append(h('section',{class:'card'},h('h2',{},'Demo roster'),
      paged(roster,p=>h('a',{class:'library-result',href:url('demo',stem,{...base,col:p.col,cls:p.cls}),
        'aria-current':subject?.col===p.col?'page':null},h('b',{},p.name),
        h('small',{},[CLS[p.cls],p.is_rec?'Recorder':''].filter(Boolean).join(' · '))),location.hash+':roster')));
  }

  const CLASS_ORDER = [1,3,7,4,6,9,5,2,8];
  function classTabs(observed,cls,href,all=true){
    const primary=CLASS_ORDER.filter(c=>observed.includes(c)||c===cls);
    const secondary=all?CLASS_ORDER.filter(c=>!primary.includes(c)):[];
    const tab=c=>h('a',{href:href(c),'aria-current':c===cls?'page':null},CLS[c]);
    return h('div',{class:'class-choices'},h('nav',{class:'scope-tabs','aria-label':'Class'},primary.map(tab)),
      secondary.length?h('details',{},h('summary',{},'Other classes'),h('nav',{class:'scope-tabs','aria-label':'Other classes'},secondary.map(tab))):null);
  }

  async function render(root,parts,q){
    const version=++revision;
    const page=h('div',{class:'library-page'});
    root.replaceChildren(page);
    if(parts[0]==='demo'&&parts[1]) await demo(page,parts[1],q,version);
    else if(parts[0]==='player'&&parts[1]) await LibraryPlayer.render(page,parts[1],q,()=>version===revision);
    else await search(page,q,version);
    if(version===revision) termify(page);
  }
  return {render,url,link,filter,replay,encounters,readBox,classTabs,CLASS_ORDER,searchLink,paged,stamp,origin};
})();
