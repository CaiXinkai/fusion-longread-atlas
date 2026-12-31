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
 }).catch(e=>{console.error(e);if($('count'))$('count').textContent=tr('位点数据加载失败','Unable to load sites')})
 const target=(o,r)=>r.i===r.l?o.pep[r.i-1]+r.i:r.i+'–'+r.l
 const href=(key,o,r)=>'fusion.html?'+new URLSearchParams({id:o.pair,residue:key,site:r.id})+'#proteinPanel'
 const name=o=>o.pair.replace('|','–')+' '+o.variant
 const warning=o=>o.reads<2?'<span class="rs-warn">低支持 · '+o.reads+' modal read · 仅复核</span>':''
 const zh = localStorage.getItem('fusion-language') === 'zh'
 const tr = (cn,en) => zh ? cn : en
 const translations = {
  "二硫键介导的二聚体消失": "Loss of disulfide-linked dimers", "与 EML4 的蛋白互作消失": "Loss of association with EML4", "蛋白降解弱于 K32R": "Less protein degradation than K32R", "蛋白降解强于两种单突变": "Greater degradation than either single mutant", "蛋白降解强于 K24R": "More protein degradation than K24R", "AKT S473 磷酸化略升，生长促进趋势不显著": "Slight increase in AKT S473 phosphorylation; growth trend not significant", "AKT 磷酸化显著降低": "Reduced AKT phosphorylation", "NIH3T3 细胞转化活性下降约 80%": "NIH3T3 transforming activity decreased by about 80%", "NIH3T3 细胞转化活性消失": "Loss of NIH3T3 transforming activity", "微管共定位下降，R = 0.42（WT 0.64）": "Reduced microtubule colocalization, R = 0.42 (WT 0.64)", "微管共定位下降，R = 0.4（WT 0.64）": "Reduced microtubule colocalization, R = 0.4 (WT 0.64)",
  "Ba/F3 细胞增殖及克隆形成促进作用消失": "Loss of proliferation and clonogenesis promotion in BaF3", "激酶失活对照未显著提高神经突生长或下游信号": "No significant increase in PC12 neurite outgrowth or downstream signaling", "与野生型 BRAF、CRAF 的互作减弱，同源二聚保留": "Reduced interaction with WT BRAF/CRAF; homodimerization retained", "报告基因转录激活能力下降": "Reduced reporter transactivation, 293T, Fig 5B and supplement 6B-C", "Ba/F3 细胞 72 h 克唑替尼 IC50 为 183.33 nM（野生型 12.33 nM）": "Ba/F3 viability 72 h, crizotinib IC50 183.33 vs WT 12.33 nM", "Ba/F3 细胞 72 h 克唑替尼 IC50 为 92.14 nM（野生型 12.33 nM）": "Ba/F3 viability 72 h, crizotinib IC50 92.14 vs WT 12.33 nM", "Ba/F3 细胞 72 h 克唑替尼 IC50 为 123.63 nM（野生型 12.33 nM）": "Ba/F3 viability 72 h, crizotinib IC50 123.63 vs WT 12.33 nM", "组合突变降低报告基因转录激活能力": "Reduced reporter transactivation, 293T, Fig 5B and supplement 6B-C",
  "YAP 报告基因活性降低": "Reduced YAP reporter activity", "转录调控能力受损": "Impaired transcriptional regulation", "与 TEAD 的蛋白互作受损": "Impaired TEAD interaction", "功能保留 · 与 EML4 的蛋白互作仍强": "Retained strong interaction with EML4", "功能保留 · MEK1/2 激活未受损": "Retained MEK1/2 activation", "二硫键介导的二聚体减少": "Reduced disulfide-linked dimers", "二硫键介导的二聚体消失": "Loss of disulfide-linked dimers", "亚细胞定位改变 · 加入三种 ALK 抑制剂之一后形成胞质斑点": "Altered localization with cytoplasmic foci upon ALK inhibitor treatment", "功能保留 · 抑制剂处理后的定位与野生型相似": "Retained WT-like localization under inhibitor treatment",
  '耐药与复敏':'Resistance and resensitization','凝聚体':'Condensates','DNA 结合':'DNA binding',
  '蛋白互作':'Protein interactions','翻译后修饰':'Post-translational modifications',
  '激酶活性':'Kinase activity','RNA 结合':'RNA binding','其他':'Other',
  'FERM 区域删除影响激酶激活':'FERM deletion alters kinase activation',
  'SUMO-1/3 修饰信号消失':'Loss of SUMO-1/3 modification signal',
  'SUMO-3 修饰信号消失':'Loss of SUMO-3 modification signal',
  '凝聚阈值相近，GGAA DNA 条件下未形成空心共凝聚体':'Similar condensation threshold, no hollow co-condensates with GGAA DNA',
  'U2OS 细胞核内形成均质凝聚体':'Homogeneous condensates in U2OS nuclei',
  '单突变分别削弱 CBFβ 结合，仍可检测':'Each single mutation reduced CBFβ binding to detectable levels',
  'E/R DNA结合缺陷对照，RUNX1c R201 对应 RUNX1b R174':'E/R DNA-binding-deficient control, RUNX1c R201 corresponds to RUNX1b R174',
  'EML4-ALK V1 塞瑞替尼、阿来替尼、布格替尼中度耐药':'EML4-ALK V1 moderate resistance to ceritinib, alectinib and brigatinib',
  'EML4-ALK 激酶失活对照 · 凝聚体研究':'EML4-ALK kinase-inactive control in a condensate study',
  '凝聚阈值升高，仅形成较小的均质共凝聚体':'Higher condensation threshold, only small homogeneous co-condensates',
  'p300 乙酰化位点':'p300 acetylation site',
  '删除 RRM1 后集落形成减少，映射仅覆盖 Pfam 匹配区':'Reduced colony formation after RRM1 deletion. Mapping covers only the Pfam match.',
  'AE9a 小鼠致白血病作用及人 HSPC 自我更新相关':'Associated with AE9a leukemogenesis in mice and human HSPC self-renewal',
  '双突变消除 CBFβ 结合':'Double mutation abolished CBFβ binding',
  '两种单突变均明显削弱 CBFβ 互作':'Both single mutations markedly reduced CBFβ interaction',
  '仍可形成均质及空心共凝聚体':'Homogeneous and hollow co-condensates still formed',
  '双突变仍保留 SHARP SPOC 互作':'Double mutant retained SHARP SPOC interaction',
  'EML4-ALK 克唑替尼耐药':'EML4-ALK resistance to crizotinib',
  'EML4-ALK 突变实验 · AKT磷酸化下降，抑制生长':'EML4-ALK mutation assay showed reduced AKT phosphorylation and growth inhibition',
  '实验浓度范围内未形成凝聚体':'No condensates at tested concentrations',
  'DNA 结合严重受损':'Severely impaired DNA binding',
  'ChIP-seq 结合近乎丧失':'Nearly complete loss of binding by ChIP-seq',
  'EML4-ALK 仅指 C1156Y + L1198F 复合突变，劳拉替尼耐药、克唑替尼复敏':'EML4-ALK C1156Y + L1198F compound mutant only, lorlatinib resistance and crizotinib resensitization'
 }
 const label = text => zh ? text : translations[text] || text
 if ($('sites')) {
  $('heading').textContent=tr('融合功能位点','Fusion functional sites')
  document.title=$('heading').textContent+' · FileDB'
  $('lead').textContent=tr('按来源实验查找目标 ORF 中保留的残基和区域。序列匹配不能证明样本存在突变、耐药或相同表型。','Find residues and regions retained in target ORFs. Sequence matches do not establish sample mutations, drug resistance or shared phenotypes.')
  $('query').placeholder=tr('搜索融合、样本、残基或药物，如 L1196M','Search fusions, samples, residues or drugs, e.g. L1196M')
  $('category').options[0].text=tr('全部功能','All functions')
  const kinds=zh?['全部实验','蛋白位点','组合突变','结构域删除']:['All experiments','Protein sites','Combined mutations','Domain deletions']
  kinds.forEach((text,i)=>$('kind').options[i].text=text)
  for(const id of ['query','category','kind']) $(id).setAttribute('aria-label',$(id).placeholder||$(id).options[0].text)
  $('lowLabel').textContent=tr('仅低支持（复核）','Low support only (review)')
  $('count').textContent=tr('加载中…','Loading…')
  $('prev').textContent=tr('上一页','Previous')
  $('next').textContent=tr('下一页','Next')
  const cols=zh?['目标融合 / 样本','亲本 → ORF','功能与实验','来源融合','证据']:['Target fusion / sample','Parent → ORF','Function and experiment','Source fusion','Evidence']
  $('columns').innerHTML=cols.map(c=>'<th>'+c+'</th>').join('')
 }
 function init(scope){
  $('coverage').textContent=tr(scope+' A 为来源实验，B 为序列推断。组合突变仅支持整组效应。RNA 尚无通过门槛的记录。','V4 searched 8,596 parent genes. Some texts and supplements remain unverified. Retained function refers only to the source assay. A indicates experimental evidence and B indicates sequence inference. Combined mutations support group effects only. No RNA records met the threshold.')
  for(const k in palette)$('category').add(new Option(label(k),k))
  let page=0
  const entries=Object.entries(records).flatMap(([key,o])=>o.items.map(r=>({o,key,r,c:category(r)})))
  function render(){
   const words=$('query').value.toLowerCase().split(/\s+/).map(w=>w.replace(/[-–—:|]/g,''))
   const hits=entries.filter(({o,r,c})=>($('low').checked===(o.reads<2))&&(!$('category').value||$('category').value===c)&&(!$('kind').value||$('kind').value===r.kind)&&words.every(w=>[name(o),o.sample,r.aa,target(o,r),r.construct,r.func,label(r.func),r.source,c,label(c),r.url].join(' ').toLowerCase().replace(/[-–—:|]/g,'').includes(w)))
   const ids=[...new Set(hits.map(x=>x.r.id))]
   const pages=Math.ceil(ids.length/20)
   const selected=new Set(ids.slice(page*20,page*20+20))
   const rows=hits.filter(x=>selected.has(x.r.id))
   $('count').textContent=tr(ids.length+' 个目标位点 · '+hits.length+' 条证据关联',ids.length+' unique sites · '+hits.length+' evidence links')
   $('page').textContent=(pages?page+1:0)+' / '+pages
   $('prev').disabled=page===0
   $('next').disabled=page+1>=pages
   $('results').parentElement.parentElement.scrollTop=0
   $('results').innerHTML=rows.map(({key,o,r,c})=>'<tr><td><a href="'+href(key,o,r)+'">'+esc(name(o))+'</a><br><small>'+esc(o.sample)+'</small>'+(o.reads<2 ? '<br>'+o.reads+tr(' 条主导读段',' modal read(s)') : '')+'</td><td><a href="'+href(key,o,r)+'">'+esc(r.aa)+' → '+target(o,r)+'</a></td><td><span class="rs-chip" style="--c:'+palette[c]+'">'+esc(label(c))+'</span> '+esc(r.construct)+'<br>'+esc(label(r.func))+'</td><td><a href="'+esc(r.url)+'" target="_blank" rel="noopener">'+esc(r.source)+'</a></td><td>'+r.sg+'<br>'+r.tg+'</td></tr>').join('') || '<tr><td colspan="5">'+tr('无匹配位点','No matching sites')+'</td></tr>'
  }
  $('prev').onclick=()=>{page--;render()}
  $('next').onclick=()=>{page++;render()}
  for(const id of ['query','category','kind','low'])$(id).oninput=()=>{page=0;render()}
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
