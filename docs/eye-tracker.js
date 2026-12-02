/* EyeTracker — adapted from Bencho's MIT-licensed Eye tracker block.
   Source: https://bencho.dev/blocks/eye-tracker?bounce=0&size=130

   The original component is React-only. FILE-DB is a dependency-free static
   site, so this adapter keeps the same spherical-eye geometry and direct DOM
   animation while exposing it as a small JavaScript class. */
class EyeTracker {
  constructor(root,{follow=60,bounce=0,size=130}={}){
    this.root=root;this.follow=follow;this.bounce=bounce;this.size=size;
    this.turn={x:0,y:0,vx:0,vy:0,tx:0,ty:0};this.raf=0;this.last=0;
    this.reduced=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    this.root.style.setProperty('--eyt-size',`${size}px`);
    this.root.innerHTML='<svg class="eyt-ball" viewBox="0 0 100 100" role="img" aria-label="Animated eyes following the pointer"><circle class="eyt-body" cx="50" cy="50" r="50"/><g class="eyt-eyes"><rect class="eyt-eye"/><rect class="eyt-eye"/></g></svg>';
    this.eyes=[...this.root.querySelectorAll('.eyt-eye')];
    this.aim=this.aim.bind(this);this.rest=this.rest.bind(this);this.tick=this.tick.bind(this);
    window.addEventListener('pointermove',this.aim,{passive:true});
    document.documentElement.addEventListener('pointerleave',this.rest);
    this.raf=requestAnimationFrame(this.tick);
  }

  /* Both eyes are points on one sphere. The eye approaching the rim narrows
     and shrinks, which makes the flat circle read as a turning ball. */
  draw(){
    const {x,y}=this.turn;const yaw=Math.asin(Math.max(-.92,Math.min(.92,x)));
    const pitch=-Math.asin(Math.max(-.92,Math.min(.92,y)));const cy=Math.cos(yaw),sy=Math.sin(yaw);
    const cp=Math.cos(pitch),sp=Math.sin(pitch);const tilt=64*x*y;
    [-.19,.19].forEach((x0,index)=>{
      const z0=Math.sqrt(1-x0*x0);const x1=x0*cy+z0*sy;const z1=-x0*sy+z0*cy;
      const y2=-z1*sp;const z2=z1*cp;const near=Math.max(0,Math.min(1,z2));
      const depth=.45+.55*near;const width=9*depth*(.7+.3*near);const height=15*depth;
      const eye=this.eyes[index];eye.setAttribute('x',(-width/2).toFixed(2));eye.setAttribute('y',(-height/2).toFixed(2));
      eye.setAttribute('width',width.toFixed(2));eye.setAttribute('height',height.toFixed(2));eye.setAttribute('rx',Math.min(4.5,width/2).toFixed(2));
      eye.setAttribute('transform',`translate(${(50+x1*50).toFixed(2)} ${(50+y2*50).toFixed(2)}) rotate(${tilt.toFixed(2)})`);
      eye.style.opacity=z2<.05?'0':'1';
    });
  }

  aim(event){
    const frame=this.root.closest('.agent-sidebar')||this.root;const f=frame.getBoundingClientRect();
    if(event.clientX<f.left||event.clientX>f.right||event.clientY<f.top||event.clientY>f.bottom)return this.rest();
    const r=this.root.getBoundingClientRect();const dx=event.clientX-(r.left+r.width/2),dy=event.clientY-(r.top+r.height/2);
    const distance=Math.hypot(dx,dy)||1;const reach=Math.max(60,Math.min(f.width,f.height)*.28);
    const far=Math.min(.85,Math.tanh(distance/reach)*(this.follow/100)*1.5);
    this.turn.tx=dx/distance*far;this.turn.ty=dy/distance*far;
  }
  rest(){this.turn.tx=0;this.turn.ty=0}
  tick(now){
    const dt=this.last?Math.min(2.5,(now-this.last)/16.67):1;this.last=now;const t=this.turn;
    if(this.reduced){t.x=t.tx;t.y=t.ty}else{
      /* Frame-normalized spring: damping is stable even after a dropped frame. */
      const k=.06,d=.34-(Math.max(0,Math.min(100,this.bounce))/100)*.22;
      t.vx+=((t.tx-t.x)*k-t.vx*d)*dt;t.vy+=((t.ty-t.y)*k-t.vy*d)*dt;t.x+=t.vx*dt;t.y+=t.vy*dt;
    }
    this.draw();this.raf=requestAnimationFrame(this.tick);
  }
  destroy(){cancelAnimationFrame(this.raf);window.removeEventListener('pointermove',this.aim);document.documentElement.removeEventListener('pointerleave',this.rest)}
}

window.EyeTracker=EyeTracker;
document.querySelectorAll('[data-eye-tracker]').forEach(node=>new EyeTracker(node,{bounce:0,size:130}));
