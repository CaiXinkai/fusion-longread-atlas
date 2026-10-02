const state={data:null,filtered:[],page:1,pageSize:25};
const $=id=>document.getElementById(id);
const fmt=n=>new Intl.NumberFormat('zh-CN').format(n||0);
const escapeHtml=value=>String(value??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));

async function loadData(){
  try{
    const response=await fetch('data/fusion-atlas.json',{cache:'no-store'});
    if(!response.ok)throw new Error(`HTTP ${response.status}`);
    state.data=await response.json();
    renderOverview();renderBurden();applyFilters();$('runStatus').textContent='数据载入完成';
  }catch(error){
    $('runStatus').textContent='数据载入失败';
    $('fusionRows').innerHTML='<tr><td colspan="7" class="empty">无法读取数据快照，请稍后重试。</td></tr>';
    console.error(error);
  }
}

function renderOverview(){
  const {counts,meta}=state.data;$('runId').textContent=meta.runId;$('sampleCount').textContent=fmt(counts.samples);
  $('cohortCount').textContent=`${fmt(counts.cancerSamples)} Cancer / ${fmt(counts.normalSamples)} Normal`;
  $('pairCount').textContent=fmt(counts.genePairs);$('breakpointCount').textContent=fmt(counts.breakpoints);$('isoformCount').textContent=fmt(counts.isoforms);
}

function applyFilters(){
  if(!state.data)return;
  const query=$('searchInput').value.trim().toLowerCase(),evidence=$('evidenceFilter').value,minCancer=Math.max(0,Number($('minCancer').value)||0),sort=$('sortBy').value;
  state.filtered=state.data.genePairs.filter(pair=>{
    const text=`${pair.id} ${pair.name} ${pair.leftGene} ${pair.rightGene}`.toLowerCase();
    const scope=evidence==='all'||(evidence==='cancer-only'&&pair.cancerSamples>0&&pair.normalSamples===0)||(evidence==='both'&&pair.cancerSamples>0&&pair.normalSamples>0)||(evidence==='normal-only'&&pair.cancerSamples===0&&pair.normalSamples>0);
    return text.includes(query)&&scope&&pair.cancerSamples>=minCancer;
  });
  const sorters={cancer:(a,b)=>b.cancerSamples-a.cancerSamples||a.normalSamples-b.normalSamples,support:(a,b)=>(b.cancerReads+b.normalReads)-(a.cancerReads+a.normalReads),isoforms:(a,b)=>b.isoforms-a.isoforms,name:(a,b)=>a.id.localeCompare(b.id)};
  state.filtered.sort(sorters[sort]);state.page=1;renderTable();
}

function renderTable(){
  const total=state.filtered.length,pages=Math.max(1,Math.ceil(total/state.pageSize));state.page=Math.min(state.page,pages);
  const start=(state.page-1)*state.pageSize,page=state.filtered.slice(start,start+state.pageSize);
  $('resultCount').textContent=`${fmt(total)} 个 Gene pair`;$('pageLabel').textContent=`第 ${state.page} / ${pages} 页`;$('prevPage').disabled=state.page<=1;$('nextPage').disabled=state.page>=pages;
  $('fusionRows').innerHTML=page.length?page.map(pair=>`<tr><td><span class="pair-name">${escapeHtml(pair.leftGene)} <span class="muted">—</span> ${escapeHtml(pair.rightGene)}<small>${escapeHtml(pair.name)}</small></span></td><td><span class="badge cancer number">${fmt(pair.cancerSamples)}</span></td><td><span class="badge normal number">${fmt(pair.normalSamples)}</span></td><td class="number">${fmt(pair.breakpoints)}</td><td class="number">${fmt(pair.isoforms)}</td><td class="number">${fmt(pair.cancerReads+pair.normalReads)}</td><td><button class="detail-button" data-id="${escapeHtml(pair.id)}" type="button">查看</button></td></tr>`).join(''):'<tr><td colspan="7" class="empty">没有符合当前条件的记录。</td></tr>';
  document.querySelectorAll('.detail-button').forEach(button=>button.addEventListener('click',()=>openDetail(button.dataset.id)));
}

function renderBurden(){
  const samples=state.data.samples.filter(s=>s.isoforms>0).slice(0,18),max=Math.max(...samples.map(s=>s.isoforms),1);
  $('burdenChart').innerHTML=samples.map(s=>`<div class="bar-row" title="${escapeHtml(s.id)} · ${fmt(s.isoforms)} isoforms"><span class="bar-label">${escapeHtml(s.cellLine||s.id)}</span><div class="bar-track"><div class="bar-fill ${s.cohort==='Normal'?'normal':''}" style="width:${Math.max(1,s.isoforms/max*100)}%"></div></div><strong class="number">${fmt(s.isoforms)}</strong></div>`).join('');
}

function openDetail(id){
  const pair=state.data.genePairs.find(x=>x.id===id);if(!pair)return;$('detailTitle').textContent=`${pair.leftGene} — ${pair.rightGene}`;
  const breakpointHtml=pair.breakpointDetails.slice(0,20).map(bp=>`<div class="breakpoint-item"><div class="mono">${escapeHtml(bp.leftChr)}:${fmt(bp.leftPos)}:${escapeHtml(bp.leftStrand)} ↔ ${escapeHtml(bp.rightChr)}:${fmt(bp.rightPos)}:${escapeHtml(bp.rightStrand)}</div><div class="muted">Cancer ${fmt(bp.cancerSamples)} · Normal ${fmt(bp.normalSamples)} · ${fmt(bp.supportReads)} reads</div><div class="iso-list">${bp.isoforms.slice(0,8).map(i=>`<div class="iso-item"><strong>${escapeHtml(i.spliceType)}</strong> · ${fmt(i.supportReads)} reads · Cancer ${fmt(i.cancerSamples)} / Normal ${fmt(i.normalSamples)}<div class="mono muted">${escapeHtml(i.junctionChain||'无内部 junction chain')}</div></div>`).join('')}${bp.isoforms.length>8?`<div class="muted">另有 ${fmt(bp.isoforms.length-8)} 个 isoform</div>`:''}</div></div>`).join('');
  const obsHtml=pair.observations.slice(0,24).map(o=>`<div class="obs-item"><strong>${escapeHtml(o.sampleId)}</strong><div>${escapeHtml(o.cellLine||'—')} · ${escapeHtml(o.cancer||'—')}</div><div class="muted">${escapeHtml(o.cohort)} · ${escapeHtml(o.platform||'—')} · ${fmt(o.reads)} reads</div></div>`).join('');
  $('detailContent').innerHTML=`<div class="detail-stats"><div><span>Cancer 样本</span><strong>${fmt(pair.cancerSamples)}</strong></div><div><span>Normal 样本</span><strong>${fmt(pair.normalSamples)}</strong></div><div><span>Breakpoints</span><strong>${fmt(pair.breakpoints)}</strong></div><div><span>Isoforms</span><strong>${fmt(pair.isoforms)}</strong></div></div><section class="detail-block"><h3>Breakpoint / Isoform 层级</h3>${breakpointHtml||'<p class="muted">无结构详情</p>'}${pair.breakpointDetails.length>20?'<p class="muted">仅显示支持度最高的 20 个 breakpoint。</p>':''}</section><section class="detail-block"><h3>样本观测</h3><div class="obs-grid">${obsHtml}</div>${pair.observations.length>24?'<p class="muted">仅显示支持度最高的 24 个样本。</p>':''}</section>`;
  $('detailDialog').showModal();
}

function toast(message){const node=$('toast');node.textContent=message;node.classList.add('show');setTimeout(()=>node.classList.remove('show'),1800)}
['searchInput','evidenceFilter','minCancer','sortBy'].forEach(id=>$(id).addEventListener(id==='searchInput'?'input':'change',applyFilters));
$('prevPage').addEventListener('click',()=>{state.page--;renderTable()});$('nextPage').addEventListener('click',()=>{state.page++;renderTable()});
$('closeDialog').addEventListener('click',()=>$('detailDialog').close());$('detailDialog').addEventListener('click',event=>{if(event.target===$('detailDialog'))$('detailDialog').close()});
$('themeButton').addEventListener('click',()=>{const root=document.documentElement,next=root.dataset.theme==='light'?'dark':'light';root.dataset.theme=next;localStorage.setItem('fusion-theme',next);toast(next==='light'?'已切换浅色模式':'已切换深色模式')});
document.addEventListener('keydown',event=>{if(event.key==='/'&&document.activeElement.tagName!=='INPUT'){event.preventDefault();$('searchInput').focus()}if(event.key==='Escape'&&$('detailDialog').open)$('detailDialog').close()});
document.documentElement.dataset.theme=localStorage.getItem('fusion-theme')||'dark';loadData();
