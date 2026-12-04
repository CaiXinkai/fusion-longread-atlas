/* Interactive dot field adapted from Bencho's MIT-licensed ASCII Wake.
   The static field is cached once. Only warm cells are redrawn while the
   pointer writes, so a dense full-width grid stays responsive. */
class ASCIIWake {
  constructor(canvas, image, artwork) {
    this.image = image;
    this.artwork = artwork;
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

  build() {
    const [width, height, dots] = this.artwork;
    this.artHeight = Math.min(this.h, Math.max(this.w * height / width,
      this.host.querySelector('.intro').offsetHeight));
    const scaleX = this.w / width;
    const scaleY = this.artHeight / height;
    this.buckets = new Map();
    this.points = dots.map(([x, y, radius, color], index) => {
      const point = { x: x * scaleX, y: y * scaleY,
        rx: radius * scaleX, ry: radius * scaleY, color: '#' + color };
      const key = this.bucket(Math.floor(point.x / 48), Math.floor(point.y / 48));
      if (!this.buckets.has(key)) this.buckets.set(key, []);
      this.buckets.get(key).push(index);
      return point;
    });
    this.heat.clear();
  }

  bucket(col, row) { return col + ',' + row; }

  paintStatic() {
    this.staticCanvas = document.createElement('canvas');
    this.staticCanvas.width = this.canvas.width;
    this.staticCanvas.height = this.canvas.height;
    const ctx = this.staticCanvas.getContext('2d');
    ctx.setTransform(this.ratio, 0, 0, this.ratio, 0, 0);
    ctx.drawImage(this.image, 0, 0, this.w, this.artHeight);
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
    for (let row = Math.floor((y-radius)/48); row <= Math.floor((y+radius)/48); row++) {
      for (let col = Math.floor((x-radius)/48); col <= Math.floor((x+radius)/48); col++) {
        for (const index of this.buckets.get(this.bucket(col, row)) || []) {
          const point = this.points[index];
          const q = ((point.x-x)**2 + (point.y-y)**2) / radius**2;
          if (q < 1) this.heat.set(index, Math.min(1, (this.heat.get(index)||0) + amount*(1-q)**2));
        }
      }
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
    const glyphs = [];
    ctx.globalCompositeOperation = 'destination-out';
    const keep=Math.exp(-dt*2.4);
    for (const [index,value] of this.heat) {
      const heat=value*keep;
      if (heat<.035) { this.heat.delete(index); continue; }
      this.heat.set(index,heat);
      const point=this.points[index], glyph=this.ramp[Math.min(this.ramp.length-1,Math.floor(heat*this.ramp.length))];
      glyphs.push([point, glyph]);
      ctx.beginPath();
      ctx.ellipse(point.x, point.y, point.rx, point.ry, 0, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalCompositeOperation = 'source-over';
    for (const [point, glyph] of glyphs) {
      const size = Math.max(9, Math.round(Math.min(point.rx, point.ry) * 2.3));
      ctx.font = '700 ' + size + 'px monospace';
      ctx.fillStyle = point.color;
      ctx.fillText(glyph, point.x, point.y);
    }
    if (this.heat.size||this.pointer.active||this.rings.length) this.raf=requestAnimationFrame(time=>this.render(time)); else this.raf=0;
  }
  run() { if (!this.raf) { this.last=performance.now(); this.raf=requestAnimationFrame(time=>this.render(time)); } }
}

const wakeCanvas=document.getElementById('asciiWake');
if (wakeCanvas) {
  const image = new Image();
  image.src = 'assets/ascii-reference.png';
  Promise.all([
    image.decode(),
    fetch('ascii-reference.json').then(response => {
      if (!response.ok) throw new Error('Unable to load ASCII reference points');
      return response.json();
    }),
  ]).then(([, artwork]) => new ASCIIWake(wakeCanvas, image, artwork))
    .catch(error => console.error(error));
}
