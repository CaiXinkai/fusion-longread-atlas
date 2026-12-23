(() => {
 const $=id=>document.getElementById(id), esc=s=>String(s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
 const palette={'耐药与复敏':'#ffc6d5','凝聚体':'#d9cdff','DNA 结合':'#ade0ff','蛋白互作':'#a8eadc','翻译后修饰':'#ffe396','激酶活性':'#ffcf9f','RNA 结合':'#def4a4','其他':'#dde6ef'}
 function category(r){
  const s=r.func
  return /耐药|复敏/.test(s)?'耐药与复敏':/激酶/.test(s)?'激酶活性':/凝聚/.test(s)?'凝聚体':/CBF|互作/.test(s)?'蛋白互作':/乙酰|SUMO|磷酸化/.test(s)?'翻译后修饰':/DNA/.test(s)?'DNA 结合':/RRM/.test(s)?'RNA 结合':'其他'
 }
 const params=new URLSearchParams(location.search)
 let records={},initial=true
 const ready=fetch('data/residues-v1.json').then(r=>r.json()).then(d=>{
  records=d.records
  if($('results'))init(d.scope)
 }).catch(e=>{console.error(e);if($('count'))$('count').textContent='位点数据加载失败'})
 const target=(o,r)=>r.i===r.l?o.pep[r.i-1]+r.i:r.i+'–'+r.l
 const href=(key,o,r)=>'fusion.html?'+new URLSearchParams({id:o.pair,residue:key,site:r.id})+'#proteinPanel'
 const name=o=>o.pair.replace('|','–')+' '+o.variant
 const warning=o=>o.reads<2?'<span class="rs-warn">低支持 · '+o.reads+' modal read · 仅复核</span>':''
 function init(scope){
  $('coverage').textContent=scope+' A 为来源实验，B 为序列推断。组合突变仅支持整组效应。RNA 尚无通过门槛的记录。'
  for(const k in palette)$('category').add(new Option(k,k))
  const entries=Object.entries(records).flatMap(([key,o])=>o.items.map(r=>({o,key,r,c:category(r)})))
  function render(){
   const words=$('query').value.toLowerCase().split(/\s+/).map(w=>w.replace(/[-–—:|]/g,''))
   const hits=entries.filter(({o,r,c})=>($('low').checked===(o.reads<2))&&(!$('category').value||$('category').value===c)&&(!$('kind').value||$('kind').value===r.kind)&&words.every(w=>[name(o),o.sample,r.aa,target(o,r),r.construct,r.func,r.source,c,r.url].join(' ').toLowerCase().replace(/[-–—:|]/g,'').includes(w)))
   $('count').textContent=new Set(hits.map(x=>x.r.id)).size+' 条去重目标 · '+hits.length+' 条实验证据关联'
   $('results').innerHTML=hits.map(({key,o,r,c})=>'<tr><td><a href="'+href(key,o,r)+'">'+esc(name(o))+'</a><br><small>'+esc(o.sample)+'</small>'+warning(o)+'</td><td><a href="'+href(key,o,r)+'">'+esc(r.aa)+' → '+target(o,r)+'</a></td><td><span class="rs-chip" style="--c:'+palette[c]+'">'+c+'</span> '+esc(r.construct)+'<br>'+esc(r.func)+'</td><td><a href="'+esc(r.url)+'" target="_blank" rel="noopener">'+esc(r.source)+'</a></td><td>'+r.sg+'<br>'+r.tg+'</td></tr>').join('')
  }
  for(const id of ['query','category','kind','low'])$(id).oninput=render
  render()
 }
 function groups(o){
  const out=[]
  for(const r of [...o.items].sort((a,b)=>a.experiment.localeCompare(b.experiment)||a.i-b.i)){
   const last=out.at(-1)
   if(last&&last.rows[0].experiment===r.experiment&&last.l+1===r.i){last.l=r.l;last.rows.push(r)}
   else out.push({i:r.i,l:r.l,rows:[r],c:category(r)})
  }
  return out.sort((a,b)=>a.i-b.i)
 }
 function mount(box,o,container,focus){
  const list=groups(o),tags=document.createElement('div')
  tags.className='rs-tags'
  const merged=[]
  for(const [idx,g] of list.entries()){
   let tag=merged.find(t=>t.c===g.c && t.l+1>=g.i)
   if(!tag){tag={i:g.i,l:g.l,c:g.c,idx:[]};merged.push(tag)}
   tag.l=Math.max(tag.l,g.l);tag.idx.push(idx)
  }
  tags.innerHTML='<strong>功能位点 '+esc(o.variant)+'</strong>'+warning(o)+merged.map(g=>'<button class="rs-chip" style="--c:'+palette[g.c]+'" data-group="'+g.idx.join(',')+'">'+g.c+' · '+target(o,g)+'</button>').join('')+'<span class="rs-note">参考序列保留 · 功能待验证</span>'
  container.after(tags)
  function select(indices,open){
   const chosen=indices.map(i=>list[i])
   for(const el of [...box.querySelectorAll('.rs-letter'),...tags.querySelectorAll('button')])el.classList.toggle('active',el.dataset.group.split(',').some(i=>indices.includes(i)))
   box.querySelector('.rs-letter.active')?.scrollIntoView({block:'center'})
   if(!open)return
   const dialog=document.createElement('dialog');dialog.className='rs-dialog'
   dialog.innerHTML='<button aria-label="关闭">×</button><b>'+esc(name(o))+' · '+esc(o.sample)+'</b>'+warning(o)+chosen.map(g=>{
    const r=g.rows[0]
    return '<article><strong>'+g.c+' · '+target(o,g)+'</strong><br>'+esc(g.rows.map(x=>x.aa).join(' / '))+' · RNA '+r.nt+'–'+g.rows.at(-1).end+'<p>'+esc(r.func)+'</p>'+esc(r.source)+' · '+esc(r.construct)+'<br>'+r.sg+' → '+r.tg+' · <a target="_blank" rel="noopener" href="'+esc(r.url)+'">'+esc(r.condition)+' ↗</a>'+(r.quote?'<p lang="en">'+esc(r.quote)+'</p>':'')+(r.kind==='group'?'<p>联合突变实验，不能推断单点效应。</p>':'')+'</article>'
   }).join('')+'<p class="rs-note">文献实验不代表此样本存在突变、耐药或相同表型。</p>'
   document.body.append(dialog);dialog.onclose=()=>dialog.remove();dialog.querySelector('button').onclick=()=>dialog.close();dialog.showModal()
  }
  const click=e=>{const b=e.target.closest('[data-group]');if(b)select(b.dataset.group.split(','),true)}
  tags.onclick=click;box.addEventListener('click',click)
  box.paintSites=()=>{
   if(box.textContent!==o.pep||box.querySelector('.rs-letter'))return
   const walker=document.createTreeWalker(box,NodeFilter.SHOW_TEXT),nodes=[]
   while(walker.nextNode())nodes.push(walker.currentNode)
   let offset=0
   for(const node of nodes){
    const frag=document.createDocumentFragment()
    for(const letter of node.data){
     offset++
     const idx=list.flatMap((g,i)=>g.i<=offset&&offset<=g.l?[i]:[])
     if(!idx.length){frag.append(letter);continue}
     const el=document.createElement('span');el.className='rs-letter';el.dataset.group=idx.join(',');el.textContent=letter
     const colors=[...new Set(idx.map(i=>palette[list[i].c]))]
     el.style.setProperty('--c',colors.length===1?colors[0]:'linear-gradient('+colors.join(',')+')')
     el.title=letter+offset+' · '+idx.map(i=>list[i].c).join(' / ');frag.append(el)
    }
    node.replaceWith(frag)
   }
  }
  box.paintSites()
  if(focus)requestAnimationFrame(()=>select(list.flatMap((g,i)=>g.rows.some(x=>x.id===focus)?[String(i)]:[]),false))
 }
 function requested(pair){const o=records[params.get('residue')];return initial&&o?.pair===pair?o:null}
 function attach(pair,selected){
  const box=$('proteinText'),wanted=requested(pair),focus=params.get('site')
  initial=false
  const o=Object.values(records).find(x=>x.pair===pair&&x.sha&&x.sha===selected.sha&&x.sample===selected.sample&&x.pep===selected.pep&&x.start===selected.start)
  if(o&&box)mount(box,o,$('proteinPanel').querySelector('.domain-list'),o===wanted?focus:null)
  if(wanted&&wanted!==o){
   const alt=document.createElement('section');alt.className='rs-alt'
   alt.innerHTML='<h3>样本 ORF · '+esc(wanted.sample)+' '+esc(wanted.variant)+'</h3><p>独立样本记录，非下方代表序列 · '+esc(wanted.iso)+'</p><pre></pre>'
   const pre=alt.querySelector('pre');pre.textContent=wanted.pep
   const panel=$('proteinPanel');if(panel)panel.before(alt);else $('detailContent').prepend(alt)
   mount(pre,wanted,pre,focus)
  }
 }
 window.ResidueUI={ready,requested,attach,paint:box=>box.paintSites?.()}
})()
