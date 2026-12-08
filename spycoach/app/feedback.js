// #/feedback: every flag people left on a level reading, newest first; click one to watch that moment
const Feedback = (()=>{
  async function render(root){
    root.innerHTML='';
    const rows = await api('feedback',{});
    const SAY = Object.fromEntries(FB_SAYS);
    root.append(h('h1',{},'Feedback'), h('p',{class:'sub'},`${rows.length} flag${rows.length===1?'':'s'} on the app's level readings. Click one to watch it. Use them to find where the level detection is wrong.`));
    const t=h('table',{},h('thead',{},h('tr',{},h('th',{},'when'),h('th',{},'demo'),h('th',{},'time'),h('th',{},'player'),h('th',{},'app said'),h('th',{},'flag says'),h('th',{},'note'))));
    const b=h('tbody'); for(const r of rows) b.append(h('tr',{class:'click',onclick:()=>openViewer(r.stem,{a:r.a>=0?r.a:null,vs:r.vs>=0?r.vs:null,at:r.b>=0?Math.max(0,r.b-25):null})},
      h('td',{class:'mono mute'},new Date(r.ts*1000).toLocaleString()), h('td',{class:'mono'},r.stem), h('td',{class:'mono'},r.t_s!=null?Math.floor(r.t_s/60)+':'+String(Math.floor(r.t_s%60)).padStart(2,'0'):'—'),
      h('td',{},(r.vs_name||'?')+(r.vs_cls?' ('+(CLS[r.vs_cls]||'')+')':'')), h('td',{},r.shown&&LV[r.shown]?lvChip(r.shown):(r.shown||'—')),
      h('td',{},h('b',{style:r.says==='right'?'color:#1d8a5a':'color:#d64545'},SAY[r.says]||r.says)), h('td',{style:'max-width:360px'},r.note||'')));
    t.append(b); root.append(h('div',{class:'card scroll'},t));
  }
  return {render};
})();
