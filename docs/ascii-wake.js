/* Interactive dot field adapted from Bencho's MIT-licensed ASCII Wake.
   The static field is cached once. Only warm cells are redrawn while the
   pointer writes, so a dense full-width grid stays responsive. */
class ASCIIWake {
  constructor(canvas) {
    this.canvas = canvas; this.ctx = canvas.getContext('2d'); this.host = canvas.parentElement;
    this.points = []; this.heat = new Map(); this.rings = [];
    this.pointer = { x:-9999, y:-9999, lx:NaN, ly:NaN, active:false };
    this.ramp = ['·', ':', '+', '#', '@']; this.raf = 0; this.last = performance.now();
    this.resize = this.resize.bind(this);
    new ResizeObserver(this.resize).observe(this.host);
    this.host.addEventListener('pointermove', event => this.move(event), { passive:true });
    this.host.addEventListener('pointerleave', () => this.leave(), { passive:true });
    this.host.addEventListener('pointerdown', event => this.press(event), { passive:true });
    this.resize();
  }

  resize() {
    const rect = this.host.getBoundingClientRect();
    this.ratio = Math.min(1.5, devicePixelRatio || 1); this.w = Math.max(1, rect.width); this.h = Math.max(1, rect.height);
    this.canvas.width = Math.round(this.w * this.ratio); this.canvas.height = Math.round(this.h * this.ratio);
    this.canvas.style.width = `${this.w}px`; this.canvas.style.height = `${this.h}px`;
    this.ctx.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
    this.build(); this.paintStatic(); this.render(performance.now());
  }

  /* A tighter staggered grid makes the field read as halftone instead of
     isolated particles. Grid coordinates let a stamp touch only nearby cells. */
  build() {
    this.gap = this.w < 720 ? 12 : 10;
    this.cols = Math.ceil(this.w / this.gap) + 3; this.rows = Math.ceil(this.h / this.gap) + 3;
    this.points = new Array(this.cols * this.rows);
    for (let row=0; row<this.rows; row++) for (let col=0; col<this.cols; col++) {
      const baseX = (col - 1 + (row & 1) * .5) * this.gap, baseY = (row - 1) * this.gap;
      const x = baseX + Math.sin(baseX * .018 + baseY * .011) * 5;
      const y = baseY + Math.sin(baseX * .014 - baseY * .02) * 4;
      this.points[row * this.cols + col] = { x, y, radius:1.7, alpha:.34, kind:'field' };
    }
    /* Larger beads form a fusion double strand on top of the field. */
    const anchor = this.w < 720 ? this.w * .43 : this.w * .40;
    const left = anchor - Math.ceil((anchor + 9) / 36) * 36, right = this.w * 1.02;
    const mid = Math.min(this.h * .40, 335), amp = Math.min(86, this.h * .12);
    for (let x=left, i=0; x<=right; x+=9, i++) {
      const phase=(x-anchor)*.026, slope=(x-anchor)*.15;
      const a={x,y:mid+slope+Math.sin(phase)*amp}, b={x,y:mid+slope-Math.sin(phase)*amp};
      this.points.push({...a,radius:5.5,alpha:.88,kind:'helix'}, {...b,radius:5.5,alpha:.88,kind:'helix'});
      if (i%4===0) for (let n=1;n<5;n++) { const f=n/5; this.points.push({x:a.x,y:a.y+(b.y-a.y)*f,radius:2.5,alpha:.7,kind:'rung'}); }
    }
    this.gridPointCount = this.cols * this.rows; this.heat.clear();
  }

  color(x, alpha) {
    const t=Math.max(0,Math.min(1,x/this.w));
    const stops=[[80,227,194],[90,170,225],[142,139,222],[255,143,112],[242,207,91]];
    const scaled=t*(stops.length-1), index=Math.min(stops.length-2,Math.floor(scaled)), mix=scaled-index;
    const rgb=stops[index].map((value,channel)=>Math.round(value+(stops[index+1][channel]-value)*mix));
    return `rgba(${rgb.join(',')},${alpha})`;
  }

  paintStatic() {
    this.staticCanvas=document.createElement('canvas'); this.staticCanvas.width=this.canvas.width; this.staticCanvas.height=this.canvas.height;
    const ctx=this.staticCanvas.getContext('2d'); ctx.setTransform(this.ratio,0,0,this.ratio,0,0);
    for (const point of this.points) { ctx.beginPath(); ctx.fillStyle=this.color(point.x,point.alpha); ctx.arc(point.x,point.y,point.radius,0,Math.PI*2); ctx.fill(); }
  }

  where(event) { const rect=this.host.getBoundingClientRect(); return {x:event.clientX-rect.left,y:event.clientY-rect.top}; }
  move(event) {
    const next=this.where(event), pointer=this.pointer;
    if (Number.isNaN(pointer.lx)) { pointer.lx=next.x; pointer.ly=next.y; }
    const distance=Math.hypot(next.x-pointer.lx,next.y-pointer.ly), steps=Math.max(1,Math.ceil(distance/20));
    for (let step=1;step<=steps;step++) { const f=step/steps; this.stamp(pointer.lx+(next.x-pointer.lx)*f,pointer.ly+(next.y-pointer.ly)*f,76,.78); }
    Object.assign(pointer,next,{lx:next.x,ly:next.y,active:true}); this.run();
  }
  leave() { this.pointer.active=false; this.pointer.lx=NaN; this.run(); }
  press(event) { const point=this.where(event); this.rings.push({...point,radius:8,life:1}); this.run(); }

  /* Heat selects a denser glyph from the ramp. Cooling walks the ramp back
     down until the cached round dot shows again. */
  stamp(x,y,radius,amount) {
    const minCol=Math.max(0,Math.floor((x-radius)/this.gap)-2), maxCol=Math.min(this.cols-1,Math.ceil((x+radius)/this.gap)+2);
    const minRow=Math.max(0,Math.floor((y-radius)/this.gap)-2), maxRow=Math.min(this.rows-1,Math.ceil((y+radius)/this.gap)+2);
    for (let row=minRow;row<=maxRow;row++) for (let col=minCol;col<=maxCol;col++) {
      const index=row*this.cols+col, point=this.points[index];
      const q=((point.x-x)**2+(point.y-y)**2)/(radius*radius);
      if (q<1) this.heat.set(index,Math.min(1,(this.heat.get(index)||0)+amount*(1-q)**2));
    }
  }

  render(now) {
    const dt=Math.min(.05,(now-this.last)/1000||.016); this.last=now;
    const ctx=this.ctx; ctx.clearRect(0,0,this.w,this.h); ctx.drawImage(this.staticCanvas,0,0,this.w,this.h);
    if (this.pointer.active) this.stamp(this.pointer.x,this.pointer.y,70,.16);
    for (const ring of this.rings) {
      const samples=Math.max(18,Math.ceil(ring.radius*.22));
      for (let i=0;i<samples;i++) { const angle=Math.PI*2*i/samples; this.stamp(ring.x+Math.cos(angle)*ring.radius,ring.y+Math.sin(angle)*ring.radius,18,.22*ring.life); }
      ring.radius+=dt*185; ring.life-=dt*.65;
    }
    this.rings=this.rings.filter(ring=>ring.life>0);
    ctx.textAlign='center'; ctx.textBaseline='middle';
    ctx.font=`700 ${Math.max(11,this.gap*1.15)}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
    const keep=Math.exp(-dt*2.4);
    for (const [index,value] of this.heat) {
      const heat=value*keep;
      if (heat<.035) { this.heat.delete(index); continue; }
      this.heat.set(index,heat);
      const point=this.points[index], glyph=this.ramp[Math.min(this.ramp.length-1,Math.floor(heat*this.ramp.length))];
      const dx=this.pointer.x-point.x,dy=this.pointer.y-point.y,distance=Math.hypot(dx,dy)||1;
      const lean=this.pointer.active&&distance<150?(1-distance/150)*4:0;
      ctx.fillStyle=this.color(point.x,.94); ctx.fillText(glyph,point.x+dx/distance*lean,point.y+dy/distance*lean);
    }
    if (this.heat.size||this.pointer.active||this.rings.length) this.raf=requestAnimationFrame(time=>this.render(time)); else this.raf=0;
  }
  run() { if (!this.raf) { this.last=performance.now(); this.raf=requestAnimationFrame(time=>this.render(time)); } }
}

const wakeCanvas=document.getElementById('asciiWake');
if (wakeCanvas) new ASCIIWake(wakeCanvas);
