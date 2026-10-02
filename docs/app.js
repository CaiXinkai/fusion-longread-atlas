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
    $('fusionRows').innerHTML='<tr><td colspan="6" class="empty">无法读取数据快照，请稍后重试。</td></tr>';
    console.error(error);
  }
}

function renderOverview(){
  const {counts,meta,samples}=state.data;
  const cancerTypes=new Set(samples.flatMap(sample=>String(sample.cancer||'').split(',')).map(x=>x.trim()).filter(Boolean));
  const cellLines=new Set(samples.map(sample=>String(sample.cellLine||'').trim()).filter(Boolean));
  $('runId').textContent=meta.runId;$('cancerTypeCount').textContent=fmt(cancerTypes.size);$('cellLineCount').textContent=fmt(cellLines.size);
  $('pairCount').textContent=fmt(counts.genePairs);$('breakpointCount').textContent=fmt(counts.breakpoints);$('isoformCount').textContent=fmt(counts.isoforms);
}

function applyFilters(){
  if(!state.data)return;
  const query=$('searchInput').value.trim().toLowerCase(),minCellLines=Math.max(0,Number($('minCellLines').value)||0),sort=$('sortBy').value;
  state.filtered=state.data.genePairs.filter(pair=>{
    const text=`${pair.id} ${pair.name} ${pair.leftGene} ${pair.rightGene}`.toLowerCase();
    return text.includes(query)&&pair.cancerCellLines>=minCellLines;
  });
  const sorters={cellLines:(a,b)=>b.cancerCellLines-a.cancerCellLines||b.cancerReads-a.cancerReads,support:(a,b)=>b.cancerReads-a.cancerReads,isoforms:(a,b)=>b.isoforms-a.isoforms,name:(a,b)=>a.id.localeCompare(b.id)};
  state.filtered.sort(sorters[sort]);state.page=1;renderTable();
}

function renderTable(){
  const total=state.filtered.length,pages=Math.max(1,Math.ceil(total/state.pageSize));state.page=Math.min(state.page,pages);
  const start=(state.page-1)*state.pageSize,page=state.filtered.slice(start,start+state.pageSize);
  $('resultCount').textContent=`${fmt(total)} 个 Gene pair`;$('pageLabel').textContent=`第 ${state.page} / ${pages} 页`;$('prevPage').disabled=state.page<=1;$('nextPage').disabled=state.page>=pages;
  $('fusionRows').innerHTML=page.length?page.map(pair=>`<tr><td><span class="pair-name">${escapeHtml(pair.leftGene)} <span class="muted">—</span> ${escapeHtml(pair.rightGene)}<small>${escapeHtml(pair.name)}</small></span></td><td><span class="badge cancer number">${fmt(pair.cancerCellLines)}</span></td><td class="number">${fmt(pair.breakpoints)}</td><td class="number">${fmt(pair.isoforms)}</td><td class="number">${fmt(pair.cancerReads)}</td><td><button class="detail-button" data-id="${escapeHtml(pair.id)}" type="button">查看</button></td></tr>`).join(''):'<tr><td colspan="6" class="empty">没有符合当前条件的记录。</td></tr>';
  document.querySelectorAll('.detail-button').forEach(button=>button.addEventListener('click',()=>openDetail(button.dataset.id)));
}

function renderBurden(){
  const burden=new Map();
  state.data.genePairs.forEach(pair=>pair.observations.forEach(obs=>{const cell=String(obs.cellLine||'').trim();if(cell){if(!burden.has(cell))burden.set(cell,new Set());burden.get(cell).add(pair.id)}}));
  const cellLines=[...burden].map(([cellLine,pairs])=>({cellLine,count:pairs.size})).sort((a,b)=>b.count-a.count||a.cellLine.localeCompare(b.cellLine)).slice(0,18);
  const max=Math.max(...cellLines.map(x=>x.count),1);
  $('burdenChart').innerHTML=cellLines.map(x=>`<div class="bar-row" title="${escapeHtml(x.cellLine)} · ${fmt(x.count)} gene pairs"><span class="bar-label">${escapeHtml(x.cellLine)}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.max(1,x.count/max*100)}%"></div></div><strong class="number">${fmt(x.count)}</strong></div>`).join('');
}

function isoformStructure(isoform,leftGene,rightGene){
  const matches=[...(isoform.junctionChain||'').matchAll(/:(\d+)->[^:;]+:(\d+)/g)].map(m=>({start:Number(m[1]),end:Number(m[2])}));
  if(!matches.length)return '<div class="structure-empty">没有可解析的内部junction结构</div>';
  const shown=matches.slice(0,14),lengths=shown.map(x=>Math.max(1,Math.abs(x.end-x.start))),max=Math.max(...lengths);
  const blocks=shown.map((segment,index)=>{const width=32+Math.round(54*Math.log1p(lengths[index])/Math.log1p(max));return `<span class="exon-block exon-${index%2}" style="width:${width}px" title="${fmt(segment.start)}–${fmt(segment.end)}"><i>${index+1}</i></span>${index<shown.length-1?'<span class="junction-link"></span>':''}`}).join('');
  return `<div class="structure-card"><div class="structure-labels"><strong>${escapeHtml(leftGene)}</strong><span>内部剪接结构 · 非基因组尺度</span><strong>${escapeHtml(rightGene)}</strong></div><div class="isoform-track">${blocks}${matches.length>shown.length?`<span class="structure-more">+${matches.length-shown.length}</span>`:''}</div><details><summary>查看junction chain坐标</summary><div class="mono muted chain-text">${escapeHtml(isoform.junctionChain)}</div></details></div>`;
}

function openDetail(id){
  const pair=state.data.genePairs.find(x=>x.id===id);if(!pair)return;$('detailTitle').textContent=`${pair.leftGene} — ${pair.rightGene}`;
  const breakpointHtml=pair.breakpointDetails.slice(0,20).map(bp=>`<div class="breakpoint-item"><div class="mono">${escapeHtml(bp.leftChr)}:${fmt(bp.leftPos)}:${escapeHtml(bp.leftStrand)} ↔ ${escapeHtml(bp.rightChr)}:${fmt(bp.rightPos)}:${escapeHtml(bp.rightStrand)}</div><div class="muted">${fmt(bp.supportReads)} reads</div><div class="iso-list">${bp.isoforms.slice(0,8).map((i,index)=>`<div class="iso-item"><div class="iso-head"><strong>Isoform ${index+1}</strong><span>${escapeHtml(i.spliceType)} · ${fmt(i.supportReads)} reads</span></div>${isoformStructure(i,pair.leftGene,pair.rightGene)}</div>`).join('')}${bp.isoforms.length>8?`<div class="muted">另有 ${fmt(bp.isoforms.length-8)} 个 isoform</div>`:''}</div></div>`).join('');
  const obsHtml=pair.observations.slice(0,24).map(o=>`<div class="obs-item"><strong>${escapeHtml(o.sampleId)}</strong><div>${escapeHtml(o.cellLine||'—')} · ${escapeHtml(o.cancer||'—')}</div><div class="muted">${escapeHtml(o.platform||'平台未记录')} · ${fmt(o.reads)} reads</div></div>`).join('');
  $('detailContent').innerHTML=`<div class="detail-stats"><div><span>癌细胞系</span><strong>${fmt(pair.cancerCellLines)}</strong></div><div><span>支持 reads</span><strong>${fmt(pair.cancerReads)}</strong></div><div><span>Breakpoints</span><strong>${fmt(pair.breakpoints)}</strong></div><div><span>Isoforms</span><strong>${fmt(pair.isoforms)}</strong></div></div><section class="detail-block"><h3>Breakpoint / Isoform 结构</h3><p class="structure-note">矩形表示内部保留片段，连线表示junction；片段宽度按长度对数缩放，仅用于结构比较。</p>${breakpointHtml||'<p class="muted">无结构详情</p>'}${pair.breakpointDetails.length>20?'<p class="muted">仅显示支持度最高的 20 个 breakpoint。</p>':''}</section><section class="detail-block"><h3>证据来源</h3><div class="obs-grid">${obsHtml}</div>${pair.observations.length>24?'<p class="muted">仅显示支持度最高的 24 条记录。</p>':''}</section>`;
  $('detailDialog').showModal();
}

function toast(message){const node=$('toast');node.textContent=message;node.classList.add('show');setTimeout(()=>node.classList.remove('show'),1800)}
['searchInput','minCellLines','sortBy'].forEach(id=>$(id).addEventListener(id==='searchInput'?'input':'change',applyFilters));
$('prevPage').addEventListener('click',()=>{state.page--;renderTable()});$('nextPage').addEventListener('click',()=>{state.page++;renderTable()});
$('closeDialog').addEventListener('click',()=>$('detailDialog').close());$('detailDialog').addEventListener('click',event=>{if(event.target===$('detailDialog'))$('detailDialog').close()});
$('themeButton').addEventListener('click',()=>{const root=document.documentElement,next=root.dataset.theme==='light'?'dark':'light';root.dataset.theme=next;localStorage.setItem('fusion-theme',next);toast(next==='light'?'已切换浅色模式':'已切换深色模式')});
document.addEventListener('keydown',event=>{if(event.key==='/'&&document.activeElement.tagName!=='INPUT'){event.preventDefault();$('searchInput').focus()}if(event.key==='Escape'&&$('detailDialog').open)$('detailDialog').close()});
document.documentElement.dataset.theme=localStorage.getItem('fusion-theme')||'dark';loadData();
