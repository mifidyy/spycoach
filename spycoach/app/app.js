const TABS = {library:Library, viewer:Viewer, cstrafe:Cstrafe, ai:AI, glossary:Glossary, feedback:Feedback, swipe:Swipe, account:Account, profile:Profile, fight:Fight};
const identity=api('account',{}).then(me=>{
  document.body.classList.toggle('archive',['expert','admin'].includes(me.role));
  return me;
});

const scrollPositions = new Map();
const focusedLinks = new Map();
let activeHash, activeSection, routeVersion = 0;
async function route(){
  const version = ++routeVersion;
  const hash = location.hash;
  const [path, query] = hash.replace(/^#\/?/,'').split('?');
  const parts = path.split('/').filter(Boolean).map(p=>{
    try { return decodeURIComponent(p); } catch { return p; }
  });
  const q = new URLSearchParams(query);
  const me = await identity;
  if(version!==routeVersion) return;
  const embedded = new URLSearchParams(location.search).get('embed')==='1';
  const archive = ['expert','admin'].includes(me.role);
  let tab = parts.shift();
  if(tab==='demos'||tab==='players'){
    if(parts.length) parts.unshift(tab==='demos'?'demo':'player');
    else q.set('kind',tab);
    tab='library';
  }
  if(!TABS[tab]) tab=archive?'library':'swipe';
  if(!archive&&!['swipe','account','profile','fight'].includes(tab)&&!(embedded&&tab==='viewer')) tab='access';
  if(activeSection){
    scrollPositions.set(activeHash,activeSection.scrollTop);
    const link=document.activeElement?.closest('a');
    if(link&&activeSection.contains(link)) focusedLinks.set(activeHash,link.getAttribute('href'));
  }
  if(activeSection?.id==='viewer'&&tab!=='viewer') Viewer.leave();
  if(activeSection?.id==='fight'&&tab!=='fight') Fight.leave();
  document.body.classList.toggle('review-mode',['swipe','account','profile','fight'].includes(tab));
  const navTab = tab==='viewer'?'library':tab==='profile'?'account':tab;
  $$('#tabs a, #tabs2 a').forEach(a=>{
    a.classList.toggle('on',a.dataset.tab===navTab);
    if(a.dataset.tab===navTab) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  });
  $('#tabs2').open=false;
  document.body.classList.toggle('on-fight',tab==='fight');
  $$('.tab').forEach(s=>s.classList.toggle('on',s.id===tab));
  activeHash=hash;
  activeSection=$('#'+tab);
  status('');
  if(tab==='access'){
    activeSection.replaceChildren(h('div',{class:'library-page'},h('div',{class:'card'},
      h('h1',{},'Library access'),
      h('p',{},'The Library and its replays require an expert or admin account.'),
      h('div',{class:'row'},
        me.guest&&me.login?h('a',{href:'/auth/login?return='+encodeURIComponent('/'+hash)},'Sign in with Discord'):null,
        h('a',{href:'#/swipe'},'Review clips')))));
    return;
  }
  try {
    await TABS[tab].render(activeSection,parts,q);
    if(version===routeVersion){
      activeSection.scrollTop=scrollPositions.get(activeHash)??scrollPositions.get(hash)??0;
      const href=focusedLinks.get(activeHash);
      if(href) $$('a',activeSection).find(a=>a.getAttribute('href')===href)?.focus({preventScroll:true});
    }
  } catch(e){
    if(version!==routeVersion) return;
    console.error(e);
    status('Could not open this page. '+e.message);
    if(embedded&&tab==='viewer') parent.postMessage({replayError:true,replayHash:hash},location.origin);
  }
}
addEventListener('hashchange', route);
route();
