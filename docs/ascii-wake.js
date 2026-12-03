/* Interactive dot field inspired by Bencho's MIT-licensed ASCII Wake.
   FileDB uses a native Canvas component so the static site needs no React runtime. */
class ASCIIWake {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.host = canvas.parentElement;
    this.points = [];
    this.pointer = { x: -9999, y: -9999, active: false };
    this.rings = [];
    this.raf = 0;
    this.last = performance.now();
    this.reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
    this.resize = this.resize.bind(this);
    this.move = this.move.bind(this);
    this.leave = this.leave.bind(this);
    this.press = this.press.bind(this);
    new ResizeObserver(this.resize).observe(this.host);
    this.host.addEventListener('pointermove', this.move, { passive: true });
    this.host.addEventListener('pointerleave', this.leave, { passive: true });
    this.host.addEventListener('pointerdown', this.press, { passive: true });
    this.resize();
  }

  resize() {
    const rect = this.host.getBoundingClientRect();
    const ratio = Math.min(2, devicePixelRatio || 1);
    this.w = Math.max(1, rect.width);
    this.h = Math.max(1, rect.height);
    this.canvas.width = Math.round(this.w * ratio);
    this.canvas.height = Math.round(this.h * ratio);
    this.canvas.style.width = `${this.w}px`;
    this.canvas.style.height = `${this.h}px`;
    this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    this.build();
    this.run();
  }

  /* The quiet field is a warped halftone grid. Its waves make the background
     feel molecular without competing with the copy on the left. */
  build() {
    const points = [];
    const gap = this.w < 720 ? 16 : 13;
    for (let y = -gap; y < this.h + gap; y += gap) {
      for (let x = -gap; x < this.w + gap; x += gap) {
        const wave = Math.sin(x * .018 + y * .011) * 9 + Math.cos(y * .024) * 5;
        const px = x + wave + ((Math.floor(y / gap) & 1) ? gap * .5 : 0);
        const py = y + Math.sin(x * .014 - y * .02) * 7;
        const copyFade = Math.max(.08, Math.min(1, (px / this.w - .18) / .5));
        points.push(this.point(px, py, 1.7 + 1.2 * copyFade, .14 + .28 * copyFade, 'field'));
      }
    }

    /* Two beaded strands and their rungs form a fusion helix. The colour seam
       moves from FileDB blue/teal into the warm literature-evidence accent. */
    const left = this.w < 720 ? this.w * .48 : this.w * .43;
    const right = this.w * 1.03;
    const mid = Math.min(this.h * .43, 350);
    const amp = Math.min(92, this.h * .13);
    const step = this.w < 720 ? 12 : 10;
    const strandA = [], strandB = [];
    for (let x = left, i = 0; x <= right; x += step, i++) {
      const phase = (x - left) * .025;
      const slope = (x - left) * .16;
      const a = [x, mid + slope + Math.sin(phase) * amp];
      const b = [x, mid + slope - Math.sin(phase) * amp];
      strandA.push(a); strandB.push(b);
      points.push(this.point(a[0], a[1], 5.6 + 2.4 * (Math.sin(phase) + 1) / 2, .9, 'helix'));
      points.push(this.point(b[0], b[1], 5.6 + 2.4 * (1 - Math.sin(phase)) / 2, .9, 'helix'));
      if (i % 4 === 0) {
        const [ax, ay] = a, [bx, by] = b;
        for (let n = 1; n < 5; n++) {
          const f = n / 5;
          points.push(this.point(ax + (bx - ax) * f, ay + (by - ay) * f, 2.7, .72, 'rung'));
        }
      }
    }
    this.points = points;
  }

  point(x, y, radius, alpha, kind) {
    return { x, y, homeX: x, homeY: y, vx: 0, vy: 0, radius, alpha, kind };
  }

  where(event) {
    const rect = this.host.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  }

  move(event) {
    Object.assign(this.pointer, this.where(event), { active: true });
    this.run();
  }

  leave() { this.pointer.active = false; this.run(); }

  press(event) {
    const { x, y } = this.where(event);
    this.rings.push({ x, y, radius: 0, life: 1 });
    this.run();
  }

  color(x, alpha) {
    const t = Math.max(0, Math.min(1, x / this.w));
    const stops = [[80,227,194],[90,170,225],[142,139,222],[255,143,112],[242,207,91]];
    const scaled = t * (stops.length - 1), i = Math.min(stops.length - 2, Math.floor(scaled)), f = scaled - i;
    const rgb = stops[i].map((value, channel) => Math.round(value + (stops[i + 1][channel] - value) * f));
    return `rgba(${rgb.join(',')},${alpha})`;
  }

  draw(now) {
    const dt = Math.min(.035, (now - this.last) / 1000 || .016);
    this.last = now;
    const ctx = this.ctx;
    ctx.clearRect(0, 0, this.w, this.h);
    let moving = false;
    for (const point of this.points) {
      let fx = (point.homeX - point.x) * 11;
      let fy = (point.homeY - point.y) * 11;
      if (this.pointer.active && !this.reduced) {
        const dx = point.x - this.pointer.x, dy = point.y - this.pointer.y;
        const distance = Math.hypot(dx, dy) || 1;
        const reach = point.kind === 'field' ? 105 : 128;
        if (distance < reach) {
          const force = (1 - distance / reach) ** 2 * (point.kind === 'field' ? 920 : 620);
          fx += dx / distance * force; fy += dy / distance * force;
        }
      }
      for (const ring of this.rings) {
        const dx = point.x - ring.x, dy = point.y - ring.y, distance = Math.hypot(dx, dy) || 1;
        const band = Math.abs(distance - ring.radius);
        if (band < 34) { const force = (1 - band / 34) * ring.life * 520; fx += dx / distance * force; fy += dy / distance * force; }
      }
      if (!this.reduced) {
        point.vx = (point.vx + fx * dt) * Math.pow(.012, dt);
        point.vy = (point.vy + fy * dt) * Math.pow(.012, dt);
        point.x += point.vx * dt; point.y += point.vy * dt;
      }
      moving ||= Math.abs(point.vx) + Math.abs(point.vy) > .05;
      ctx.beginPath();
      ctx.fillStyle = this.color(point.homeX, point.alpha);
      ctx.arc(point.x, point.y, point.radius, 0, Math.PI * 2);
      ctx.fill();
    }
    this.rings = this.rings.filter(ring => { ring.radius += dt * 190; ring.life -= dt * .72; return ring.life > 0; });
    if (moving || this.pointer.active || this.rings.length) this.raf = requestAnimationFrame(time => this.draw(time));
    else this.raf = 0;
  }

  run() { if (!this.raf) { this.last = performance.now(); this.raf = requestAnimationFrame(time => this.draw(time)); } }
}

const wakeCanvas = document.getElementById('asciiWake');
if (wakeCanvas) new ASCIIWake(wakeCanvas);
