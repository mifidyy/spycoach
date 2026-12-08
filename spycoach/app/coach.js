// Coaching consumes recorded positions through the decision block. Replay outcomes are separate.
const Coach = (() => {
  const referenceStem = '2026-06-09_20-51-33';
  const examples = [
    {stem:referenceStem, pov:15, subject:3, decision:12052, result:12062,
      title:'Fuel-Black · Wide circle'},
    {stem:referenceStem, pov:15, subject:3, decision:11584, result:11613,
      title:'Fuel-Black · Too late to go wide'}
  ];
  const WINDOW = .24;
  const MAX_RANGE = 240;
  const MIN_APPROACH = 78;
  const BODY_CLEARANCE = 26;
  const radians = deg => deg*Math.PI/180;
  const angle = (x,y) => Math.atan2(y,x)*180/Math.PI;
  const angleDiff = (a,b) => ((a-b+540)%360)-180;
  const dot = (a,b) => a[0]*b[0]+a[1]*b[1];
  const xy = p => [p.x,p.y];
  const minus = (a,b) => [a[0]-b[0], a[1]-b[1]];
  const dist = (a,b) => Math.hypot(...minus(a,b));

  function frameAt(pos,a,b,t){
    const us=pos(a,t), them=pos(b,t);
    return us&&them&&[us.x,us.y,us.z,them.x,them.y,them.z,them.yaw].every(Number.isFinite)?{us,them}:null;
  }

  function observation(pos,a,b,block,step){
    const n=Math.max(3,Math.round(WINDOW/step));
    if(block<n) return null;
    const frames=Array.from({length:n+1},(_,i)=>frameAt(pos,a,b,block-n+i));
    if(frames.some(f=>!f)) return null;
    const past=frames[0], current=frames.at(-1);
    const delta=minus(xy(current.us),xy(current.them)), range=Math.hypot(...delta);
    if(range<1||Math.abs(current.us.z-current.them.z)>45) return null;
    const radial=delta.map(x=>x/range), tangent=[-radial[1],radial[0]];
    const velocity=who=>minus(xy(current[who]),xy(past[who])).map(x=>x/(n*step));
    const us=velocity('us'), them=velocity('them');
    if(Math.hypot(...us)>450||Math.hypot(...them)>500) return null;
    const facings=frames.map(({us,them})=>Math.abs(angleDiff(angle(us.x-them.x,us.y-them.y),them.yaw)));
    const ours=dot(us,tangent), theirs=dot(them,tangent);
    const facing=facings.at(-1);
    const tracking=facings.filter(v=>v<=30).length>=Math.ceil(.75*frames.length)&&
      Math.abs(ours)>=100&&Math.abs(theirs)>=85&&Math.sign(ours)===-Math.sign(theirs);
    return {current,them,range,facing,tracking,ours,side:Math.sign(ours),radial,tangent};
  }

  function pointSegment(point,a,b){
    const ab=minus(b,a), len=dot(ab,ab);
    const u=len?Math.max(0,Math.min(1,dot(minus(point,a),ab)/len)):0;
    return dist(point,[a[0]+u*ab[0],a[1]+u*ab[1]]);
  }

  function clearance(route,walls,z){
    const minX=Math.min(...route.map(p=>p[0]))-BODY_CLEARANCE, maxX=Math.max(...route.map(p=>p[0]))+BODY_CLEARANCE;
    const minY=Math.min(...route.map(p=>p[1]))-BODY_CLEARANCE, maxY=Math.max(...route.map(p=>p[1]))+BODY_CLEARANCE;
    const nearby=walls.filter(([x0,y0,x1,y1,bottom,top])=>top>=z+18&&bottom<=z+74&&top-bottom>=24&&
      Math.max(x0,x1)>=minX&&Math.min(x0,x1)<=maxX&&Math.max(y0,y1)>=minY&&Math.min(y0,y1)<=maxY);
    const initial=nearby.map(([x0,y0,x1,y1])=>pointSegment(route[0],[x0,y0],[x1,y1]));
    for(let i=1;i<route.length;i++){
      const from=route[i-1],to=route[i],samples=Math.ceil(dist(from,to)/10);
      for(let j=1;j<=samples;j++){
        const u=j/samples, p=[from[0]+(to[0]-from[0])*u,from[1]+(to[1]-from[1])*u];
        if(nearby.some(([x0,y0,x1,y1],k)=>pointSegment(p,[x0,y0],[x1,y1])<Math.min(initial[k],BODY_CLEARANCE)-1)) return false;
      }
    }
    return true;
  }

  function wideRoute(o,width){
    const {us,them}=o.current;
    const direction=angle(o.radial[0],o.radial[1]);
    const relative=angleDiff(direction,them.yaw);
    const sweep=Math.max(35,135-o.side*relative);
    const r0=o.range;
    const points=[xy(us)];
    for(let i=1;i<=10;i++){
      const f=i/10, a=radians(direction+o.side*sweep*f);
      const radius=r0+(58-r0)*f+width*Math.sin(Math.PI*f);
      points.push([them.x+Math.cos(a)*radius,them.y+Math.sin(a)*radius]);
    }
    return points;
  }

  function getPlan({pos,a,b,block,step,map,actors=()=>[],weapon=()=>null,authored=false}){
    const o=observation(pos,a,b,block,step);
    if(!o||o.current.us.cls!==8||o.range>MAX_RANGE) return null;
    const {us,them}=o.current;
    const speed=Math.hypot(...o.them);
    const cue=speed>=55?[them,{x:them.x+o.them[0]*.15,y:them.y+o.them[1]*.15,z:them.z}]:null;
    const context={block,cue,origin:authored?'Hand-authored checkpoint · recorded tracks':'Recent recorded motion'};
    if(o.range<MIN_APPROACH&&o.facing<65&&Math.abs(o.ours)>70){
      const retreat=[xy(us),[us.x+o.radial[0]*120,us.y+o.radial[1]*120]];
      return {...context,move:'disengage',title:'Reset the approach',
        observed:'You are already close and still in front of him.',
        action:'Move away to regain space. Re-enter only if you can reach his side before he turns.',
        exit:'If the retreat is blocked, take the nearest visible way out. Do not commit to another swing from this angle.',
        route:map?.walls?.length&&clearance(retreat,map.walls,us.z)?retreat:null};
    }
    if(!o.tracking) return null;
    if(!map?.walls?.length||map.estimated){
      return {...context,move:'unverified',title:'Check the space beside him',
        observed:'He is turning with your sideways approach to keep you in front.',
        action:'Keep going around the side you are already taking only if you can see enough space.',
        exit:'Turn out if you cannot see a clear route to his shoulder.',route:null};
    }
    const visibleBody=(p,route)=>Math.abs(p.z-us.z)<68&&route.slice(1).some(point=>dist(point,xy(p))<BODY_CLEARANCE*1.4);
    const openRoutes=[26,0].map(width=>wideRoute(o,width)).filter(route=>clearance(route,map.walls,us.z));
    const route=openRoutes.find(points=>!actors(block).some(p=>visibleBody(p,points)));
    if(!route&&openRoutes.length){
      return {...context,move:'crowded',title:'Wait for a clear side',
        observed:'He is following you, and another player is in the space around his shoulder.',
        action:'Reposition until the route is clear.',
        exit:'Move away from contact if either player closes in.',route:null};
    }
    if(!route){
      return {...context,move:'blocked',title:'Reset before the wall',
        observed:'He is following your sideways approach, and the route around this side runs into map geometry.',
        action:'Break off and look for an approach with more space.',
        exit:'If he closes the distance as you leave, keep moving away from contact.',route:null};
    }
    return {...context,move:'wide-circle',title:'Continue the wide circle',
      observed:'He is moving across with you to keep you in front.',
      action:'Keep going around this side while you have room. Aim past his shoulder.'+
        (weapon(block)==='other'?' Get the knife ready before you commit to the back.':' Swing only when you reach his back and the knife can connect.'),
      target:{angleDeg:135,radiusUnits:58,side:o.side>0?'counterclockwise':'clockwise'},
      exit:'If he turns early and keeps you in front, or a wall takes away your route, break off and reset.',
      route};
  }

  function findCue({block,step,...input}){
    const start=Math.max(0,block-Math.round(1.1/step));
    let decision=null;
    for(let t=block;t>=start;t--){
      const plan=getPlan({block:t,step,...input});
      if(!decision){
        if(plan) decision=plan;
      }else if(!plan||plan.move!==decision.move||plan.target?.side!==decision.target?.side){
        break;
      }else{
        decision=plan;
      }
    }
    return decision;
  }

  const exampleURL=(entry,base='')=>{
    const q=new URLSearchParams({a:entry.pov,vs:entry.subject,at:entry.decision,lesson:entry.decision,...(base?{from:base}:{})});
    return '#/viewer/'+encodeURIComponent(entry.stem)+'?'+q;
  };

  return {examples,getPlan,findCue,exampleURL};
})();
