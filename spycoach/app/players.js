const LibraryPlayer = (() => {
  const count = (profile,cls) => profile.classes.find(c=>c.cls===cls)?.levels?.n_fights||profile.encounters?.[cls]?.n||0;

  async function render(root,sid,q,current){
    const {url,link,filter,classTabs,CLASS_ORDER,searchLink,encounters,readBox,paged,stamp,replay}=Library;
    const vs=q.get('vs'), stem=q.get('demo');
    const profile=await api('player/'+encodeURIComponent(sid)+(vs?'?'+new URLSearchParams({vs}):''),{});
    if(!current()) return;
    const explicit=Number(q.get('cls'));
    const subjectClass=Number(q.get('subjectClass'));
    const cls=q.get('cls')==='all'?'all':CLS[explicit]?explicit:CLS[subjectClass]?subjectClass:count(profile,1)?1:
      CLASS_ORDER.slice().sort((a,b)=>count(profile,b)-count(profile,a))[0];
    const base={q:q.get('q'),kind:q.get('kind'),cls,vs,demo:stem};
    const scope = changes => url('player',sid,{...base,...changes});
    if(q.get('cls')!==String(cls)){
      const hash=scope();
      history.replaceState(history.state,'',hash);
      activeHash=hash;
    }
    const observed=profile.classes.filter(c=>count(profile,c.cls)).map(c=>c.cls);
    const className=CLS[cls];
    const p=profile.player;
    root.append(...[link(searchLink(q),'← Library'),h('h1',{},p.name),
      p.aliases?.some(a=>a!==p.name)?h('p',{class:'mute'},'Also known as '+p.aliases.filter(a=>a!==p.name).slice(0,5).join(', ')):null,
      h('div',{class:'scope-actions'},filter(p.name,searchLink(q)),className?filter(className,scope({cls:'all'})):null,
        stem?filter(stamp(stem),scope({demo:null})):null,vs?filter(profile.vs_name||vs,scope({vs:null})):null),
      classTabs(observed,cls,c=>scope({cls:c})),
      className?h('p',{class:'legend'},count(profile,cls)+' '+className+' encounters across recordings'):null].filter(Boolean));

    const params=new URLSearchParams(className?{cls}:{});
    if(vs) params.set('vs',vs);
    if(stem) params.set('stem',stem);
    const [fights,demo]=await Promise.all([
      api('fights/'+encodeURIComponent(sid)+'?'+params,{}),
      stem?api('demolevels/'+encodeURIComponent(stem)):null
    ]);
    if(!current()) return;
    const rows=fights.fights.map(f=>({...f,pov:f.b,subject:f.a,name:p.name,showDemo:!stem}));
    const v=profile.verdicts?.[cls];
    const local=demo?.players.find(x=>x.sid===sid&&x.cls===cls)?.here;
    const opponent=profile.classes.find(c=>c.cls===cls)?.levels;
    const scoped=stem&&vs?null:stem?local:vs?opponent:null;
    const verdict=stem||vs?(scoped?.label?labelChip(scoped.label):null):(v?lvVerdictChip(v):null);
    const support=stem||vs?scoped?.voting||scoped?.voting_fights:v?.fights||v?.encounters;
    const evidence=stem&&vs?null:stem||vs?scoped?.why:opponent?.why;
    const details=evidence?.length?h('details',{},h('summary',{},'Movement evidence'),h('ul',{},evidence.map(w=>h('li',{},w.text)))):null;
    const empty=rows.length?'No clear movement read in this scope.':
      ('No '+(className?className+' ':'')+'encounters'+(stem?' in this demo':vs?' against this opponent':'')+'.');
    if(className) root.append(readBox((stem?'This demo':vs?'Against '+(profile.vs_name||vs):'All demos')+' · '+className,verdict,
      support?support+' supporting encounters':(!stem&&!vs&&v?.src==='confirmed'?'Confirmed player profile':null),rows,details,empty,stem||vs?counterCode(scoped?.label):v?.code));
    if(!vs){
      const examples=(profile.reviewed||[]).filter(r=>(!className||r.cls===cls)&&(!stem||r.stem===stem));
      if(examples.length) root.append(h('section',{class:'card'},h('h2',{},'Expert-reviewed movement'),
        paged(examples,r=>link(replay(r.stem,{a:r.a,vs:r.b,at:r.s,encounter:r.s,end:r.e,
          subjectClass:r.cls}), (CLS[r.cls]||'')+' · '+r.level+(r.pattern?' · '+(r.pattern==='3j'?'3 juking':'3 pattern'):'')+' · '+stamp(r.stem)),
          location.hash+':expert-examples')));
    }
    root.append(encounters(rows,{empty}));
    const demoList=new Map(profile.demos.filter(d=>!className||d.cls===className).map(d=>[d.stem,d]));
    for(const row of rows) if(!demoList.has(row.stem)) demoList.set(row.stem,{stem:row.stem});
    if(stem) root.append(h('p',{},link(url('demo',stem,{q:q.get('q'),kind:q.get('kind')}),'Open demo roster')));
    if(demoList.size) root.append(h('section',{class:'card'},h('h2',{},'Recordings'),
      paged([...demoList.values()],d=>h('a',{href:scope({demo:d.stem}),class:'library-result','aria-current':d.stem===stem?'page':null},
        h('b',{},d.map||stamp(d.stem)),d.map?h('small',{},stamp(d.stem)):null),location.hash+':recordings')));
    if(!stem&&!vs&&className) root.append(momentPicker(sid,cls,replay));
    const data=h('details',{class:'card'},h('summary',{},'Player details'),
      h('p',{},p.sid+' · '+p.hours.toFixed(1)+' h · '+p.demos+' demos · '+p.stabs+' backstabs'),
      profile.opponents.length?h('label',{class:'scope-select'},'Opponent',
        h('select',{onchange:e=>go(scope({vs:e.target.value||null}))},
          h('option',{value:''},'Everyone'),profile.opponents.map(o=>h('option',{value:o.sid,selected:vs===o.sid},o.name)))):null);
    if(profile.swing) data.append(h('h3',{},'Recorded knife swings'),h('p',{},profile.swing.n+' swings'),
      h('ul',{},profile.swing.by_type?.map(r=>h('li',{},r.type+' · '+pc(r.share,0)+' of swings · '+pc(r.stab,0)+' backstabs'))||[]));
    root.append(data);
  }

  function momentPicker(sid,cls,replay){
    const list=h('div',{class:'moment-results'});
    const kinds=[['trick','Trickstabs'],['normal','Normal stabs'],['swing','Missed swings'],['stabbed','Times stabbed']];
    let request=0;
    const select=h('select',{'aria-label':'Moment type',onchange:async()=>{
      const id=++request;
      if(!select.value){ list.replaceChildren(); return; }
      list.textContent='Loading moments…';
      try {
        const kind=select.value;
        const r=await api('pmoments/'+encodeURIComponent(sid)+'?'+new URLSearchParams({kind,cls}));
        if(id!==request) return;
        list.replaceChildren(r.items?.length?Library.paged(r.items,m=>h('a',{class:'library-result',
          href:replay(m.stem,{a:m.col,at:m.b,k:kind,...(m.vs>=0?{vs:m.vs}:{})})},
          h('b',{},momentText(m)),h('small',{},Library.stamp(m.stem)+' · '+Math.floor(m.t_s/60)+':'+String(Math.floor(m.t_s%60)).padStart(2,'0'))),location.hash+':'+kind):
          h('p',{class:'mute'},r.ready?'No moments of this type.':'The moments index is unavailable.'));
      } catch { if(id===request) list.textContent='Could not load moments.'; }
    }},h('option',{value:''},'Choose a moment type'),kinds.map(([value,label])=>h('option',{value},label)));
    return h('details',{class:'card'},h('summary',{},'Browse moments'),select,list);
  }
  return {render};
})();
