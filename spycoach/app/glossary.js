// Glossary: every term used in the app, with its tutorial part, or an explicit own definition where the tutorial has no word.
const Glossary = (() => {
  async function render(root, parts){
    root.innerHTML=''; const g = await (await fetch('/static/glossary.json')).json();
    const q = h('input',{placeholder:'search a term…',style:'width:320px'});
    root.append(h('h1',{},'Glossary'), h('p',{class:'sub'},'The words of the circle-strafing tutorial series are used as the author uses them (part number shown). Where the tutorial has no word, the term is marked “our term” and defined here. Every measured quantity says how it is measured.'), q);
    const box=h('div',{style:'margin-top:12px;display:grid;gap:8px;max-width:900px'}); root.append(box);
    function draw(){ const f=q.value.toLowerCase(); box.innerHTML=''; for(const e of g){ if(f && !(e.term+' '+e.def+' '+e.measured).toLowerCase().includes(f)) continue;
      box.append(h('div',{class:'card',id:'g-'+e.id,style:parts[0]===e.id?'outline:2px solid var(--accent)':''}, h('div',{class:'row'},h('b',{},e.term),h('span',{class:'tag'},e.src==='tutorial'?'tutorial, part '+e.part:e.src==='discord'?'community definition':'our term')), h('div',{style:'margin:4px 0'},e.def), e.measured?h('div',{class:'legend'},'Measured as: '+e.measured):null)); } }
    q.oninput=draw; draw(); if(parts[0]){ const el=$('#g-'+parts[0]); if(el) el.scrollIntoView(); }
  }
  return {render};
})();
