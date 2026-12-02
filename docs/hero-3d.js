(()=>{
  const hero=document.querySelector('.home-hero');
  const canvas=document.getElementById('heroMoleculeCanvas');
  const layer=hero?.querySelector('.hero-molecule-layer');
  if(!hero||!canvas||!layer)return;

  const context=canvas.getContext('2d',{alpha:true});
  const reduced=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const pointer={x:-9999,y:-9999,down:false,startX:0,startY:0,baseX:0,baseY:0};
  let viewX=0,viewY=0,targetX=0,targetY=0,width=0,height=0,dpr=1,frame=0,last=0;
  const particles=[];
  const palette=['80,227,194','91,174,238','124,136,238','255,145,103','255,198,91'];

  function resize(){
    const box=hero.getBoundingClientRect();width=box.width;height=box.height;dpr=Math.min(2,window.devicePixelRatio||1);
    canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);canvas.style.width=`${width}px`;canvas.style.height=`${height}px`;
    context.setTransform(dpr,0,0,dpr,0,0);
    if(!particles.length){
      const count=Math.max(28,Math.min(64,Math.round(width/24)));
      for(let i=0;i<count;i++)particles.push({x:width*(.38+Math.random()*.65),y:Math.random()*height,z:.25+Math.random()*.95,r:2+Math.random()*5,vx:(Math.random()-.5)*.08,vy:(Math.random()-.5)*.06,color:palette[i%palette.length],seed:Math.random()*Math.PI*2});
    }
  }

  function position(event){const rect=hero.getBoundingClientRect();return{x:event.clientX-rect.left,y:event.clientY-rect.top}}
  hero.addEventListener('pointermove',event=>{
    const p=position(event);pointer.x=p.x;pointer.y=p.y;
    if(pointer.down){targetY=Math.max(-7,Math.min(7,pointer.baseY+(p.x-pointer.startX)*.022));targetX=Math.max(-5,Math.min(5,pointer.baseX-(p.y-pointer.startY)*.018))}
  },{passive:true});
  hero.addEventListener('pointerdown',event=>{if(event.target.closest('a,button,input,select,textarea'))return;const p=position(event);pointer.down=true;pointer.startX=p.x;pointer.startY=p.y;pointer.baseX=targetX;pointer.baseY=targetY;hero.classList.add('is-dragging');hero.setPointerCapture?.(event.pointerId)});
  const release=event=>{pointer.down=false;hero.classList.remove('is-dragging');targetX*=.35;targetY*=.35;try{hero.releasePointerCapture?.(event.pointerId)}catch(_){/* already released */}};
  hero.addEventListener('pointerup',release);hero.addEventListener('pointercancel',release);
  hero.addEventListener('pointerleave',()=>{pointer.x=-9999;pointer.y=-9999;if(!pointer.down){targetX=0;targetY=0}});

  function draw(now){
    const dt=Math.min(2.5,last?(now-last)/16.67:1);last=now;
    viewX+=(targetX-viewX)*.045*dt;viewY+=(targetY-viewY)*.045*dt;
    const idle=reduced?0:Math.sin(now*.00012)*1.6;
    hero.style.setProperty('--hero-rx',`${(viewX+idle*.18).toFixed(3)}deg`);
    hero.style.setProperty('--hero-ry',`${(viewY+idle).toFixed(3)}deg`);
    hero.style.setProperty('--hero-rz',`${(reduced?0:Math.sin(now*.000075)*.7).toFixed(3)}deg`);

    context.clearRect(0,0,width,height);
    for(const particle of particles){
      if(!reduced){particle.x+=particle.vx*dt*particle.z;particle.y+=particle.vy*dt*particle.z;particle.y+=Math.sin(now*.00035+particle.seed)*.015*dt}
      if(particle.x>width+30)particle.x=width*.34;if(particle.x<width*.32)particle.x=width+24;
      if(particle.y>height+24)particle.y=-20;if(particle.y<-24)particle.y=height+20;
      const dx=particle.x-pointer.x,dy=particle.y-pointer.y,distance=Math.hypot(dx,dy)||1;
      if(distance<105){const force=(1-distance/105)*2.4*particle.z;particle.x+=dx/distance*force*dt;particle.y+=dy/distance*force*dt}
      const radius=particle.r*(.65+particle.z*.55);const alpha=.13+particle.z*.2;
      const glow=context.createRadialGradient(particle.x,particle.y,0,particle.x,particle.y,radius*3.2);
      glow.addColorStop(0,`rgba(${particle.color},${alpha+.18})`);glow.addColorStop(.35,`rgba(${particle.color},${alpha})`);glow.addColorStop(1,`rgba(${particle.color},0)`);
      context.fillStyle=glow;context.beginPath();context.arc(particle.x,particle.y,radius*3.2,0,Math.PI*2);context.fill();
      context.fillStyle=`rgba(${particle.color},${Math.min(.72,alpha+.28)})`;context.beginPath();context.arc(particle.x,particle.y,radius,0,Math.PI*2);context.fill();
    }
    frame=requestAnimationFrame(draw);
  }
  resize();window.addEventListener('resize',resize,{passive:true});frame=requestAnimationFrame(draw);
  window.addEventListener('pagehide',()=>cancelAnimationFrame(frame),{once:true});
})();
