const sendReview = async (path, data) => {
  const response=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const body=await response.json();
  if(!response.ok) throw Error(body.error||'Save failed');
  return body;
};

const Swipe=(()=>{
  const moves=[['0','0 / 2','Straight in or out'],['1','1','Keeps you in front'],['1i','1 inside','Turns the strafe'],
    ['4','4','Goes around'],
    ['4.1','4.1','Around, then backs off'],['4.2','4.2','Widens the circle'],['4.3','4.3','Cuts a corner'],['open_4.3','Open 4.3','Cuts your path in open space']];
  const level3Options=[['','No pattern marked'],['3','3 · Between two spots'],['3j','3 juking · Quick reversals']];
  // Not enough info = the clip shows too little to recognize the movement. Demo stopped too early = the recording ended before the encounter did (recorder died, left range, disconnected).
  const outcomes=[['one_sided','Only one engaged','Only one of them is fighting the other'],['other_target','Watching someone else','The player is busy with a different target'],
    ['not_a_fight','No fight','They are not fighting each other'],['not_enough_info','Can’t tell','The clip does not show enough to recognize the movement'],
    ['demo_ended','Demo stopped too early','The recording ended before the encounter did (recorder died or went out of range)']];
  let root,frame,panel,strip,notice,cards=[],i=0,locked=false,auto=true,count=0,routeKey=null,seen=[],mode=viewPrefs().mode;
  let routeVersion=0,replayVersion=0,replayHash='',replayReady=false,replayError=false,impact=null;
  const notes=new Map(),patterns=new Map();
  let varies=false;
  // what you answered this session, so you can go back, see it and change it: trail = [{cards, i, key}], view = index into it (-1 = the live queue), live = the queue you left
  let trail=[],view=-1,live=null;
  let noSpy=localStorage.getItem('spycoach.nospy')!=='0';
  const shownPlayers=new Set();       // 'subject:class' of every card shown, so the queue does not show the same player on another class
  let canTrash=false,isAdmin=false;   // experts and the admin can trash a clip; only the admin a whole demo        // "Hide spy vs spy" filter, on until you turn it off
  const current=()=>cards[i];
  const btn=(label,fn,attrs={})=>h('button',{type:'button',onclick:fn,...attrs},label);
  const mobileReview=matchMedia('(max-width:820px)');
  function resetReviewScroll(){
    panel.parentElement.scrollTop=0;
    if(mobileReview.matches)root.scrollTop=0;
  }
  function answerLabel(code,level3){
    const label=moves.find(m=>m[0]===code)?.[1]||outcomes.find(o=>o[0]===code)?.[1]||(code==='unclear'?'Can’t tell':code==='3j'?'3 juking':code);
    return level3?(level3==='3j'?'3 juking':'3')+' + '+label:label;
  }
  function play(index){
    i=index;
    const c=current();
    if(c.answered)auto=false;
    const q=new URLSearchParams({a:c.a,vs:c.b,at:c.s,clip:c.s+'-'+c.e,m:mode,cam:viewPrefs().cam,replay:++replayVersion});
    replayHash='#/viewer/'+encodeURIComponent(c.stem)+'?'+q;
    replayReady=false;replayError=false;
    if(frame.dataset.stem===c.stem&&frame.contentWindow.location.search==='?embed=1') frame.contentWindow.location.hash=replayHash;
    else frame.src='/?embed=1'+replayHash;
    frame.dataset.stem=c.stem;
    draw();
    if(c.answered&&!c.review)loadReview(c);
  }
  function showCues(seek=null){
    const c=current();
    if(replayReady)frame.contentWindow.postMessage({replayHash,reviewCues:c?.answered?c.review?.cues||[]:[],selectedCue:c?.selectedCue,seek},location.origin);
  }
  async function loadReview(c){
    if(c.reviewLoading)return;
    const version=routeVersion;
    c.reviewLoading=true;c.reviewError='';
    try{
      const result=await api('review-read?'+new URLSearchParams({key:c.key}),{});
      if(c.answered)c.review=result;
      if(version===routeVersion&&c.answered)impact=result.impact;
    }catch(err){c.reviewError=err.message;}
    finally{
      c.reviewLoading=false;
      if(version===routeVersion&&current()===c){draw();showCues();}
    }
  }
  function feedback(c){
    if(!c.review)return h('div',{class:'detector-read'},c.reviewError
      ?h('p',{role:'status'},c.reviewError,' ',btn('Retry',()=>loadReview(c)))
      :h('p',{role:'status'},'Loading detector read…'));
    const {read,cues}=c.review;
    const pattern=cues.some(cue=>cue.id.startsWith('two_points:'));
    const answer=read.level?'Level '+answerLabel(read.level):read.fight?'Fight found · movement unclear':cues.length?'Local movement observed · fight unconfirmed':'No fight found';
    const selected=cues.find(x=>x.id===c.selectedCue);
    const flagged=selected&&c.review.flagged.includes(selected.id);
    const editor=h('textarea',{rows:3,maxlength:500,placeholder:'Describe what the player did or what the detector missed.',
      oninput:e=>notes.set(c.key,e.target.value)},notes.get(c.key)??c.review.note);
    return h('section',{class:'detector-read','aria-label':'Detector read'},
      h('div',{class:'context'},'Detector read'),
      h('h2',{},answer),
      pattern?h('p',{class:'sub'},'Possible level 3 pattern. The player returned to two lateral points during this clip.'):null,
      h('p',{class:'sub'},'The rules check who is engaged, then compare the players’ sideways movement, reversals and changes in distance.'),
      cues.length?h('details',{class:'movement-cues',open:true},
        h('summary',{},'Movement cues'),
        h('div',{class:'cue-times'},...cues.map(cue=>btn(cue.seconds.toFixed(1)+' s · '+cue.label,()=>{
          c.selectedCue=cue.id;showCues(cue.at);draw();
          if(mobileReview.matches)resetReviewScroll();
          panel.querySelector('.cue-times [aria-pressed="true"]')?.focus({preventScroll:true});
        },{'aria-pressed':cue===selected?'true':'false',title:cue.why}))),
        selected?h('p',{class:'sub cue-detail'},selected.why):null
      ):h('p',{class:'sub'},'No movement cues were marked in this clip.'),
      h('div',{class:'review-note'},
        h('label',{},'Note on this read',editor),
        h('small',{},'Notes and cue flags go to the review team. Structured answers supply training labels.'),
        h('div',{class:'row'},btn('Save note',()=>saveFeedback(c),{disabled:locked}),
          selected?btn(flagged?'Remove cue flag':'Flag this cue',()=>saveFeedback(c,selected,!flagged),{disabled:locked}):null)));
  }
  async function saveFeedback(c,cue=null,flagged=true){
    if(locked)return;
    const version=routeVersion;
    const note=(notes.get(c.key)??c.review.note).trim();
    locked=true;
    for(const b of panel.querySelectorAll('.detector-read button'))b.disabled=true;
    try{
      await sendReview('review-note',{key:c.key,note,cue:cue?.id||null,flagged});
      c.review.note=note;
      if(cue){
        c.review.flagged=c.review.flagged.filter(id=>id!==cue.id);
        if(flagged)c.review.flagged.push(cue.id);
      }
      if(version===routeVersion&&current()===c)notice.textContent=cue?(flagged?'Movement cue flagged.':'Cue flag removed.'):'Note saved.';
    }catch(err){if(version===routeVersion&&current()===c)notice.textContent=err.message;}
    finally{if(version===routeVersion){locked=false;if(current()===c)draw();}}
  }
  function draw(){
    const c=current();
    const disabled=!replayReady||locked||c.answered;
    const replayStatus=replayError?h('p',{role:'status'},'Couldn’t load the replay. ',btn('Retry replay',()=>play(i))):
      !replayReady?h('p',{role:'status'},'Loading replay…'):null;
    const canBack=view===-1?trail.length>(trail.at(-1)?.key===c.key?1:0):view>0;
    const nav=canBack||view!==-1?h('div',{class:'trail'},canBack?btn('← Previous clip',back,{disabled:locked,title:'Your previous answer: see it and change it'}):null,
      view===-1?null:btn(view+1<trail.length||live?'Forward →':'Back to new encounters',forward,{disabled:locked}),
      view===-1?null:h('span',{},'Your earlier answers · '+(view+1)+' of '+trail.length)):null;
    const pickedBlock=c.answered?h('div',{class:'picked'},h('span',{},'You picked ',h('b',{},answerLabel(c.picked,c.picked_level3))),
      btn('Change answer',change,{disabled:locked,title:'Removes your answer so you can pick again'})):null;
    const chain=btn('Auto-advance',()=>{auto=!auto;draw();},{title:'Play the encounters back to back',disabled:c.answered,'aria-pressed':String(auto)});
    const pauseChain=()=>{auto=false;chain.setAttribute('aria-pressed','false');};
    strip.replaceChildren(...(cards.length>1?[h('strong',{},'Encounters'),...cards.map((_,j)=>btn(String(j+1),()=>{if(!locked){auto=false;play(j);}},{class:j===i?'selected':'','aria-label':'Encounter '+(j+1),'aria-pressed':String(j===i)})),chain]:[]),
      btn(mode==='3d'?'Top down':'3D view',()=>{mode=mode==='3d'?'2d':'3d';setViewPref({mode});play(i);}));
    const annotation=h('fieldset',{class:'review-note',disabled},
      h('label',{class:'review-varies'},h('input',{type:'checkbox',checked:varies,onchange:e=>{varies=e.target.checked;}}),
        'Varies across encounters'),
      h('label',{},'Note (optional)',h('textarea',{rows:2,maxlength:500,placeholder:'What changed, and when?',
        'aria-describedby':'review-note-help',onfocus:pauseChain,onpointerdown:pauseChain,
        oninput:e=>{pauseChain();notes.set(c.key,e.target.value);}},notes.get(c.key)||'')),
      h('small',{id:'review-note-help'},'Saved with your answer.'));
    const pattern=patterns.get(c.key)||'';
    const level3=h('label',{class:'review-pattern'},'Add level 3',
      h('select',{disabled,onfocus:pauseChain,onpointerdown:pauseChain,onchange:e=>{
        pauseChain();patterns.set(c.key,e.target.value);
      }},level3Options.map(([code,label])=>h('option',{value:code,selected:code===pattern},label))));
    const otherOutcomes=outcomes.filter(([code])=>code!=='not_enough_info');
    const options=h('details',{class:'review-optional'},h('summary',{},'Add detail or report a clip issue'),
      level3,annotation,h('div',{class:'outcomes'},otherOutcomes.map(([code,text,tip])=>btn(text,()=>answer(code),{disabled,title:tip}))));
    panel.replaceChildren(...[
      h('h1',{},'Read '+c.name+'’s movement'),
      h('p',{class:'whoiswho'},h('i',{style:'background:'+viewPrefs().opponent}),'Against ',h('b',{},c.enemy),' · ',CLS[c.cls]||'Unknown class',' · ',c.map),
      replayStatus,pickedBlock,
      ...(c.answered?[
        h('div',{class:'row review-next'},btn('Next review →',continueReview,{disabled:locked,class:'pri'}),
          h('a',{href:'#/account'},'Scoreboard')),
        impact?h('p',{class:'sub personal-progress'},impact.reviewed+' reviewed · '+impact.confirmed+' independently confirmed'):null,
        feedback(c)
      ]:[
        ...(c.spy_duel?[h('p',{class:'duel-context'},'Spy duel · Look for what they fall back to after a stab attempt.')]:[]),
        h('div',{class:'moves'},moves.map(([code,level,desc])=>{
          const b=btn('',()=>answer(code),{class:'move','aria-label':level+' '+desc,disabled});
          b.append(h('b',{},level),h('span',{},desc));return b;
        })),
        btn('Can’t tell',()=>answer('not_enough_info'),{class:'review-uncertain',disabled}),
        options
      ]),
      nav,
      h('div',{class:'foot'},h('a',{href:'#/account'},'Scoreboard'),
        btn(noSpy?'Spies: hidden':'Spies: shown',toggleSpy,{title:'Filter: leave out every clip where the player you would recognize is a spy (even a disguised one), so nobody has to recognise a spy. Who he fights does not matter.',class:noSpy?'on':''}),
        c.answered?null:btn('Skip player →',()=>next(),{title:'Nothing is saved'})),
      ...(canTrash?[h('div',{class:'trash-row'},h('span',{},'Bad data?'),
        btn('Trash clip',()=>trash('clip'),{disabled:locked,title:'Remove this clip from the queue for everyone (restorable on the Scoreboard)'}),
        ...(isAdmin?[btn('Trash whole demo',()=>trash('demo'),{disabled:locked,title:'Remove every clip of this demo from the queue (restorable on the Scoreboard)'})]:[]))]:[])].filter(Boolean));
  }
  async function next(key){
    if(locked)return;
    const version=routeVersion;
    locked=true;cards=[];i=0;replayReady=false;view=-1;live=null;
    resetReviewScroll();
    notes.clear();patterns.clear();varies=false;
    panel.replaceChildren(h('h1',{},'Finding an encounter…')); strip.replaceChildren();
    try{
      const q=new URLSearchParams({skip:seen.slice(-100).join(',')});
      if(key) q.set('key',key); else{ if(noSpy) q.set('nospy','1'); if(shownPlayers.size) q.set('pl',[...shownPlayers].slice(-60).join(',')); }
      const loaded=await api('review-card?'+q,{});
      if(version!==routeVersion)return;
      cards=loaded;
      if(!cards.length){ frame.removeAttribute('src');delete frame.dataset.stem;
        panel.replaceChildren(h('h1',{},key?'Clip unavailable':'You’re caught up'),btn('Find another encounter',()=>{seen=[];shownPlayers.clear();next();}));return; }
      seen.push(...cards.map(c=>c.key));cards.forEach(c=>c.subject&&shownPlayers.add(c.subject+':'+c.cls));auto=!key;play(0);
    }catch(err){ if(version===routeVersion)panel.replaceChildren(h('h1',{},'Couldn’t load this clip'),h('p',{},err.message),btn('Retry',()=>next(key))); }
    finally{if(version===routeVersion)locked=false;}
  }
  async function answer(code){
    if(locked||!replayReady||!current()||current().answered)return;
    const version=routeVersion,card=current(),key=card.key;
    const note=(notes.get(key)||'').trim();
    const annotated=Boolean(note||varies);
    const move=moves.find(m=>m[0]===code);
    const level3=move?(patterns.get(key)||null):null;
    const label=answerLabel(code,level3);
    locked=true;
    panel.querySelectorAll('.moves button,.outcomes button,.review-note,.review-pattern select').forEach(el=>el.disabled=true);
    try{ const saved=await sendReview('recognize',{key,answer:code,note,varies,level3});count++;
      if(version!==routeVersion)return;
      Object.assign(card,{answered:true,picked:code,picked_level3:level3,picked_at:saved.at});
      if(!trail.some(e=>e.key===key))trail.push({cards,i,key});
      notice.textContent='Saved · '+label+(annotated?' · with note':'');
    }catch(err){if(version===routeVersion){notice.textContent=err.message;locked=false;draw();}return;}
    locked=false;auto=false;draw();resetReviewScroll();loadReview(card);
  }
  function continueReview(){
    if(view!==-1){forward();return;}
    if(routeKey){location.hash='#/swipe';return;}
    const unseen=cards.findIndex((c,j)=>j>i&&!c.answered);
    if(unseen!==-1){auto=false;play(unseen);return;}
    next();
  }
  function showTrail(n){
    if(view===-1)live={cards,i};
    view=n;cards=trail[n].cards;auto=false;
    notes.clear();patterns.clear();
    play(trail[n].i);
  }
  function back(){
    if(locked)return;
    const n=view===-1?trail.length-(trail.at(-1)?.key===current()?.key?2:1):view-1;
    if(n>=0)showTrail(n);
  }
  function forward(){
    if(locked||view===-1)return;
    if(view+1<trail.length){view+=1;cards=trail[view].cards;auto=false;play(trail[view].i);return;}
    view=-1;
    if(live){cards=live.cards;const index=live.i;live=null;play(index);}else next();
  }
  async function trash(scope){
    const c=current();
    if(locked||!c)return;
    locked=true;
    try{await sendReview('trash',scope==='demo'?{stem:c.stem}:{key:c.key});notice.textContent=(scope==='demo'?'Demo':'Clip')+' trashed · restore it on the Scoreboard';}
    catch(err){notice.textContent=err.message;locked=false;draw();return;}
    locked=false;await next();
  }
  async function change(){
    const c=current();
    if(locked||!c?.answered)return;
    locked=true;draw();
    try{
      await sendReview('undo-review',{key:c.key});
      Object.assign(c,{answered:false,picked:null,picked_level3:null,review:null,selectedCue:null});
      notes.delete(c.key);patterns.delete(c.key);auto=false;showCues();
      count=Math.max(0,count-1);
      notice.textContent='Answer removed · pick again';
    }catch(err){notice.textContent=err.message;}
    finally{locked=false;}
    draw();
  }
  function toggleSpy(){
    noSpy=!noSpy;localStorage.setItem('spycoach.nospy',noSpy?'1':'0');
    if(noSpy&&!routeKey&&view===-1&&cards.length)next();else draw();
  }
  // View settings: a small gear over the clip that opens when you hover or focus it. Everything is saved in this browser and shared with the viewer.
  function viewSettings(){
    const P=()=>viewPrefs();
    const seg=(key,options,after)=>h('div',{class:'seg'},options.map(([value,label])=>{
      const b=h('button',{type:'button',class:P()[key]===value?'on':'',onclick:()=>{setViewPref({[key]:value});b.parentNode.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===b));after&&after(value);}},label);return b;}));
    const toggle=(key,label,after)=>h('label',{class:'vs-check'},h('input',{type:'checkbox',checked:P()[key],onchange:e=>{setViewPref({[key]:e.target.checked});after&&after();}}),label);
    const color=(key,label)=>h('label',{class:'vs-color'},h('input',{type:'color',value:P()[key],oninput:e=>{setViewPref({[key]:e.target.value});if(current())draw();}}),label);
    const body=h('div',{class:'vs-body'},
      h('div',{class:'vs-row'},h('span',{},'Camera'),seg('cam',[['orbit','Follow'],['ego','Ego: opponent’s eyes'],['ego_b','Ego: player’s eyes']]),
        h('small',{class:'vs-hint'},'Ego = first person. The opponent’s view shows their arm and knife; the player’s view is the one you are recognizing.')),
      h('div',{class:'vs-row'},h('span',{},'View'),seg('mode',[['3d','3D'],['2d','Top down']],value=>{mode=value;if(current())play(i);})),
      h('div',{class:'vs-row'},h('span',{},'Colours'),toggle('highlight','Mark who is who',()=>current()&&draw()),color('subject','Player you recognize'),color('opponent','Opponent')),
      h('div',{class:'vs-row'},h('span',{},'Show'),toggle('hitbox','Hitboxes'),toggle('models','Models'),toggle('map','Map'),toggle('viewmodel','Arm + knife (ego)')));
    return h('div',{class:'view-settings',tabindex:0,'aria-label':'View settings'},h('span',{class:'vs-gear'},'⚙ View'),body);
  }
  // keys work whichever part of the page has focus: they are passed on to the player in the frame (A / D skip, W / S speed, Space tap = pause, hold = fast forward)
  const PLAYER_KEYS=new Set(['Space','KeyA','KeyD','KeyW','KeyS','ArrowLeft','ArrowRight','Comma','Period','Home']);
  function passKey(e){
    if(!root?.classList.contains('on')||!frame?.contentWindow||e.ctrlKey||e.metaKey||e.altKey||!PLAYER_KEYS.has(e.code)) return;
    const t=e.target;
    if(t===frame||t.tagName==='TEXTAREA'||t.tagName==='SELECT'||(e.code==='Space'&&t.closest?.('button,a,summary'))||
      (t.tagName==='INPUT'&&!['checkbox','range','button'].includes(t.type))) return;
    e.preventDefault();if(e.repeat&&e.type==='keydown')return;
    try{frame.contentWindow.dispatchEvent(new frame.contentWindow.KeyboardEvent(e.type,{code:e.code,key:e.key,shiftKey:e.shiftKey,repeat:e.repeat,bubbles:true}));}catch(_){}
  }
  addEventListener('keydown',passKey);addEventListener('keyup',passKey);
  addEventListener('message',e=>{
    if(e.origin!==location.origin||e.source!==frame?.contentWindow||!current()||e.data?.replayHash!==replayHash)return;
    if(e.data.replayReady||e.data.replayError){
      replayReady=Boolean(e.data.replayReady);replayError=Boolean(e.data.replayError);draw();showCues();
    }else if(root.classList.contains('on')&&!locked&&auto&&e.data.clipEnd&&cards.length>1){
      play((i+1)%cards.length);
    }
  });
  async function render(el,parts,q){
    const key=q.get('clip');
    if(root===el&&routeKey===key&&!key)return;
    root=el;routeKey=key;routeVersion++;locked=false;trail=[];view=-1;live=null;
    const role=(await identity).role;canTrash=['expert','admin'].includes(role);isAdmin=role==='admin';
    frame=h('iframe',{title:'Encounter replay',allow:'fullscreen'});
    panel=h('aside',{class:'read-panel'});strip=h('div',{class:'transport'});notice=h('div',{class:'notice',role:'status'});
    root.replaceChildren(h('div',{class:'review-shell'},h('div',{class:'screen'},frame,viewSettings(),strip),h('div',{class:'review-side'},notice,panel)));
    await next(key);
  }
  return {render,answerLabel};
})();

function submissionHistory(heading,refresh){
  const list=h('div'),notice=h('p',{class:'history-notice',role:'status'});
  const more=h('button',{type:'button',onclick:()=>load(),hidden:true},'Load more');
  const details=h('details',{class:'submission-history'},heading,notice,list,more);
  let cursor=null,started=false;

  function submission(item){
    const label=Swipe.answerLabel(item.answer,item.pattern);
    const undo=h('button',{type:'button','aria-label':'Undo '+label+' submission'},'Undo');
    const title=item.name||item.stem||'Encounter';
    const clip=item.stem?h('a',{class:'sign-in',href:'#/swipe?clip='+encodeURIComponent(item.key)},title):title;
    const row=h('article',{class:'score-note'},
      h('div',{class:'submission-top'},h('strong',{},label),undo),
      h('div',{class:'row'},clip,item.map?h('span',{},item.map):null,h('time',{},new Date(item.at*1000).toLocaleString())),
      item.varies?h('div',{},'Varies across encounters'):null,item.note?h('p',{},item.note):null);
    undo.onclick=async()=>{
      undo.disabled=true;
      try{
        const result=await sendReview('undo-review',{key:item.key,at:item.at});
        row.remove();
        notice.textContent=result.removed?'Submission undone.':'That submission has already changed.';
        if(!list.children.length&&cursor&&!more.disabled)await load();
      }catch(err){
        notice.textContent=err.message;undo.disabled=false;return;
      }
      refresh().catch(err=>status(err.message));
    };
    return row;
  }

  async function load(){
    started=true;more.disabled=true;
    try{
      const path='review-history'+(cursor?'?'+new URLSearchParams({before:cursor}):'');
      const page=await api(path,{});
      list.append(...page.items.map(submission));
      cursor=page.next;
      more.hidden=!cursor;more.textContent='Load more';
      notice.textContent=list.children.length?'':'No submissions yet.';
    }catch(err){
      notice.textContent=err.message;more.hidden=false;more.textContent='Retry';
    }finally{more.disabled=false;}
  }
  details.ontoggle=()=>{if(details.open&&!started)load();};
  return details;
}

// ---- people: leaderboards, public profiles, admin badges
function personLine(r,extra){
  return h('a',{class:'person',href:'#/profile/'+encodeURIComponent(r.id),title:'Open profile'},avatarEl(r,30),h('span',{class:'pname'},r.name),
    ...(r.badges||[]).map(b=>badgeEl(b)),extra||null);
}
function leaderboard(data,me){
  let which=localStorage.getItem('spycoach.board')==='verified'?'verified':'all';
  const body=h('div',{class:'board'});
  const tabs=h('div',{class:'seg'});
  const paint=()=>{
    tabs.replaceChildren(...[['all','Everyone'],['verified','Verified']].map(([k,label])=>
      h('button',{type:'button',class:which===k?'on':'',onclick:()=>{which=k;localStorage.setItem('spycoach.board',k);paint();}},label)));
    const rows=which==='all'?data.board_all:data.board;
    body.replaceChildren(h('p',{class:'sub'},which==='all'?'Every encounter a signed-in reviewer has answered, confirmed or not.':'Only answers an independent expert confirmed. Credit comes from an expert recognizing the same thing.'));
    if(!rows.length)body.append(h('p',{},which==='all'?'The first reviews will appear here.':'The first confirmed recognitions will appear here.'));
    rows.forEach((r,k)=>body.append(h('div',{class:'score-row'+(me.id&&r.id===me.id?' me':'')},h('span',{class:'rank'},String(k+1)),personLine(r),h('b',{},r.n))));
  };
  paint();
  return h('div',{},h('div',{class:'row board-head'},h('h2',{},'Leaderboard'),tabs),body);
}
function adminMembers(data,refresh){
  const box=h('div',{});
  for(const m of data.members){
    const roleBtn=h('button',{type:'button'},m.role==='expert'?'Remove expert access':'Grant expert access');
    roleBtn.onclick=async()=>{roleBtn.disabled=true;try{await sendReview('grant',{id:m.id,role:m.role==='expert'?'member':'expert'});await refresh();}catch(err){status(err.message);roleBtn.disabled=false;}};
    const chips=h('span',{class:'chips'},...m.badges.map(b=>h('span',{class:'chip-x'},badgeEl({...b},true),b.slug==='expert'?null:
      h('button',{type:'button','aria-label':'Remove badge '+b.label,title:'Remove badge',onclick:async()=>{try{await sendReview('badge',{id:m.id,slug:b.slug,remove:true});await refresh();}catch(err){status(err.message);}}},'×'))));
    const label=h('input',{type:'text',maxlength:24,placeholder:'Badge name'}),icon=h('input',{type:'text',maxlength:4,placeholder:'😀',class:'emoji'});
    const pic=h('select',{},h('option',{value:''},'(emoji only)'),...data.emoticons.map(f=>h('option',{value:f},f)));
    const add=h('button',{type:'button'},'Give badge');
    add.onclick=async()=>{add.disabled=true;try{await sendReview('badge',{id:m.id,label:label.value,icon:icon.value,image:pic.value});await refresh();}catch(err){status(err.message);add.disabled=false;}};
    box.append(h('details',{class:'member'},h('summary',{},h('span',{},m.name+' · '+m.role),chips),
      h('div',{class:'member-tools'},m.role==='admin'?null:roleBtn,h('div',{class:'badge-form'},label,icon,pic,add))));
  }
  return box;
}
const Account={async render(root){
  const me=await identity;
  const reviewed=h('b'),confirmed=h('b'),historyHeading=h('summary'),scores=h('div'),progress=h('section',{class:'review-progress'});
  let refreshVersion=0;
  async function refresh(){
    const version=++refreshVersion;
    const data=await api('recognitions',{});
    if(version!==refreshVersion)return;
    reviewed.textContent=data.reviewed;confirmed.textContent=data.confirmed;
    historyHeading.textContent='Your submissions ('+data.reviewed+')';
    const impact=data.impact;
    const bench=data.benchmark;
    progress.replaceChildren(h('h2',{},'Review impact'),
      h('p',{},'Your reviews challenged ',h('b',{},String(impact.contested)),impact.contested===1?' detector read.':' detector reads.',
        ' An independent expert backed ',h('b',{},String(impact.supported)),' of those corrections.'),
      ...(impact.cues_flagged?[h('p',{class:'sub'},impact.cues_flagged+(impact.cues_flagged===1?' movement cue flagged for review.':' movement cues flagged for review.'))]:[]),
      h('p',{class:'sub'},'The community has '+data.expert_labels+(data.expert_labels===1?' clip':' clips')+
        ' with a settled expert label. The trainer uses eligible expert answers in batches.'),
      ...(bench?[h('div',{class:'benchmark'},h('strong',{},'Last fight benchmark'),
        h('p',{},bench.examples+' usable examples · '+bench.held_out+' held-out reviews'),
        h('p',{},'Balanced accuracy · live rules '+Math.round(100*bench.rules)+'% · trial model '+Math.round(100*bench.candidate)+'%'))]:[]));
    scores.replaceChildren();
    renderScores(scores,data);
  }
  const box=h('div',{class:'scorecard'},h('div',{class:'row who'},avatarEl(me,56),h('h1',{},me.guest?'Your session':me.name)),
    h('div',{class:'metrics'},h('div',{},reviewed,'Reviewed'),h('div',{},confirmed,'Confirmed')));
  if(me.guest)box.append(me.login?h('a',{href:'/auth/login',class:'sign-in'},'Sign in with Discord'):h('p',{class:'sub'},'Guest review is open. Discord sign-in is awaiting setup.'),
    h('p',{class:'sub'},'Sign in to get a public profile, a picture and badges next to your name.'));
  else box.append(h('a',{class:'sign-in',href:'#/profile/'+encodeURIComponent(me.id)},'My public profile'));
  box.append(progress,submissionHistory(historyHeading,refresh),scores);
  await refresh();
  root.replaceChildren(box);

  function renderScores(box,data){
  box.append(leaderboard(data,me));
  if(me.role==='admin'&&data.notes?.length){
    box.append(h('h2',{},'Review notes'));
    for(const n of data.notes){
      box.append(h('div',{class:'score-note'},
        h('div',{class:'row'},h('a',{class:'sign-in',href:'#/swipe?clip='+n.key},'Watch clip'),
          h('span',{},n.reviewer),n.varies?h('span',{},'Varies across encounters'):null),
        n.note?h('p',{},n.note):null));
    }
  }
  if(data.cue_flags?.length){
    box.append(h('h2',{},'Flagged movement cues'));
    for(const flag of data.cue_flags)box.append(h('div',{class:'score-note'},
      h('div',{class:'row'},h('a',{class:'sign-in',href:'#/swipe?clip='+flag.key},flag.label),' · '+flag.reviewer),
      flag.note?h('p',{},flag.note):null));
  }
  if(data.trash){
    box.append(h('h2',{},'Trashed data'),h('p',{class:'sub'},data.trash.length?'Taken out of the queue for everyone. Restore anything trashed by mistake.':'Nothing trashed. Experts and the admin can trash a clip or a whole demo from Swipe.'));
    for(const t of data.trash){
      const restore=h('button',{type:'button'},'Restore');
      restore.onclick=async()=>{restore.disabled=true;try{await sendReview('trash',t.scope==='demo'?{stem:t.ref,restore:true}:{key:t.ref,restore:true});await refresh();}catch(err){status(err.message);restore.disabled=false;}};
      box.append(h('div',{class:'score-row'},h('span',{},t.scope==='demo'?'Demo '+t.ref:h('a',{class:'sign-in',href:'#/swipe?clip='+t.ref},'Clip'+(t.stem?' · '+t.stem:'')),' · by '+t.name),restore));
    }
  }
  if(data.members){box.append(h('h2',{},'Reviewers, permissions and badges'),
      h('p',{class:'sub'},'Experts get a random emoticon badge when you grant access. Open a name to hand out a custom badge.'),adminMembers(data,refresh));}
  if(data.replies?.length){
    box.append(h('h2',{},'Clip replies'));
    for(const r of data.replies){
      const item=h('p',{},h('a',{class:'sign-in',href:'#/swipe?clip='+r.key},'Watch clip'),' · ',r.body);
      for(const url of JSON.parse(r.attachments)) if(url.startsWith('https://')) item.append(' ',h('a',{href:url,rel:'noreferrer',target:'_blank'},'Attachment'));
      box.append(item);
    }
  }
  }
}};

const Profile={async render(root,parts){
  const id=parts[0];
  if(!id){location.hash='#/account';return;}
  root.replaceChildren(h('p',{class:'sub',style:'padding:24px'},'Loading profile…'));
  let p;
  try{p=await api('profile/'+encodeURIComponent(id),{});}catch(_){root.replaceChildren(h('div',{class:'scorecard'},h('h1',{},'No such reviewer'),h('p',{class:'sub'},'Only signed-in reviewers have a public profile.'),h('a',{class:'sign-in',href:'#/account'},'Back to the leaderboard')));return;}
  const tile=(value,label,tip)=>h('div',{class:'tile',title:tip||''},h('b',{},value),h('span',{},label));
  const date=t=>t?new Date(t*1000).toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}):'–';
  const answers=Object.entries(p.answers).sort((a,b)=>b[1]-a[1]);
  const top=answers.length?answers[0][1]:1;
  const next=MILESTONES_UI.map(m=>({...m,have:m.kind==='reviewed'?p.reviewed:p.confirmed})).filter(m=>m.have<m.need).sort((a,b)=>(a.need-a.have)-(b.need-b.have))[0];
  const box=h('div',{class:'scorecard profile'},
    h('div',{class:'row who'},avatarEl(p,84),h('div',{},h('h1',{},p.name),
      h('div',{class:'role'},p.role==='admin'?'Admin':p.role==='expert'?'Expert reviewer':'Reviewer',p.rank?' · #'+p.rank+' by reviews':'','')),),
    h('div',{class:'badges'},...p.badges.map(b=>badgeEl({...b},true)),...p.milestones.map(m=>badgeEl(m,true))),
    h('div',{class:'tiles'},tile(p.reviewed,'Reviewed'),tile(p.confirmed,'Confirmed','Answers an independent expert confirmed'),
      tile(p.agreement==null?'–':Math.round(p.agreement*100)+'%','Agreement','Of the clips experts settled, how often this reviewer matched'),
      tile(p.streak+(p.streak===1?' day':' days'),'Streak'),tile(p.today,'Last 24 h'),tile(p.notes,'Notes written')),
    next?h('div',{class:'goal'},h('span',{},'Next badge: ',h('b',{},next.icon+' '+next.label),' · '+(next.need-next.have)+' more '+next.kind),
      h('progress',{max:next.need,value:next.have})):null,
    answers.length?h('div',{class:'dist'},h('h2',{},'What they answer'),...answers.map(([a,n])=>h('div',{class:'dist-row'},h('span',{},Swipe.answerLabel(a)),
      h('div',{class:'bar'},h('i',{style:`width:${Math.max(3,n/top*100)}%`})),h('b',{},n)))):h('p',{class:'sub'},'No reviews yet.'),
    h('p',{class:'sub'},'Reviewing since '+date(p.first)+' · last answer '+date(p.last)),
    h('a',{class:'sign-in',href:'#/account'},'← Leaderboard'));
  root.replaceChildren(box);
}};
const MILESTONES_UI=[{kind:'reviewed',need:1,label:'First look',icon:'👀'},{kind:'reviewed',need:25,label:'Apprentice',icon:'🔍'},{kind:'reviewed',need:100,label:'Regular',icon:'🎯'},
  {kind:'reviewed',need:500,label:'Veteran',icon:'🛡️'},{kind:'reviewed',need:2000,label:'Legend',icon:'👑'},
  {kind:'confirmed',need:10,label:'Sharp eye',icon:'🦅'},{kind:'confirmed',need:50,label:'Eagle eye',icon:'🦉'},{kind:'confirmed',need:200,label:'Oracle',icon:'🔮'}];
