const state={data:null,filtered:[],page:1,pageSize:25,detailCache:new Map()};
const DATA_VERSION='fe3fc79-platform-transcripts';
const $=id=>document.getElementById(id);
const fmt=n=>new Intl.NumberFormat('zh-CN').format(n||0);
const escapeHtml=value=>String(value??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));

async function loadData(){
  try{
    const response=await fetch(`data/fusion-atlas.json?v=${DATA_VERSION}`,{cache:'no-store'});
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
  const cellLines=(state.data.cellLineBurden||[]).slice(0,18),max=Math.max(...cellLines.map(x=>x.genePairs),1);
  $('burdenChart').innerHTML=cellLines.map(x=>`<div class="bar-row" title="${escapeHtml(x.cellLine)} · ${fmt(x.genePairs)} gene pairs"><span class="bar-label">${escapeHtml(x.cellLine)}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.max(1,x.genePairs/max*100)}%"></div></div><strong class="number">${fmt(x.genePairs)}</strong></div>`).join('');
}

function detailShard(id){return String([...id].reduce((sum,char)=>sum+char.charCodeAt(0),0)%64).padStart(2,'0')}

async function loadDetail(id){
  if(state.detailCache.has(id))return state.detailCache.get(id);
  const response=await fetch(`data/details/${detailShard(id)}.json?v=${DATA_VERSION}`,{cache:'no-store'});
  if(!response.ok)throw new Error(`Detail HTTP ${response.status}`);
  const shard=await response.json();
  Object.entries(shard).forEach(([key,value])=>state.detailCache.set(key,value));
  return state.detailCache.get(id);
}

function compressedOffset(model,position){
  const exons=model.exons||[];let total=0,offset=0,cursor=model.start;
  for(const [start,end] of exons){const intron=Math.max(0,start-cursor);const exon=Math.max(1,end-start+1);total+=intron*.01+exon;cursor=end+1}
  total+=Math.max(0,model.end-cursor+1)*.01;cursor=model.start;
  for(const [start,end] of exons){const intron=Math.max(0,start-cursor);if(position<start){offset+=Math.max(0,position-cursor)*.01;return Math.max(0,Math.min(1,offset/total))}offset+=intron*.01;const exon=Math.max(1,end-start+1);if(position<=end){offset+=Math.max(0,position-start);return Math.max(0,Math.min(1,offset/total))}offset+=exon;cursor=end+1}
  offset+=Math.max(0,position-cursor)*.01;return Math.max(0,Math.min(1,offset/total));
}

function genePanel(model,breakpoint,x,width,color){
  if(!model)return {svg:`<rect x="${x}" y="132" width="${width}" height="2" fill="#607885"/><text x="${x+width/2}" y="116" text-anchor="middle" fill="#8fa8b7">无规范转录本注释</text>`,breakX:x+width/2};
  const map=position=>x+compressedOffset(model,position)*width,baseY=142;
  const exons=(model.exons||[]).map(([start,end])=>`<rect x="${map(start).toFixed(1)}" y="${baseY-12}" width="${Math.max(5,map(end)-map(start)).toFixed(1)}" height="24" rx="2" fill="${color}"/>`).join('');
  const breakX=map(breakpoint),arrow=model.strand==='-'?'←':'→';
  const match=model.annotationMatch?` · mapped to ${escapeHtml(model.gene||model.annotationMatch)}`:'';
  return {breakX,svg:`<text x="${x+width/2}" y="38" text-anchor="middle" class="gene-name" fill="${color}">${escapeHtml(model.queryGene||model.gene)} (${model.strand})</text><text x="${x+width/2}" y="60" text-anchor="middle" class="transcript-label">${escapeHtml(model.transcriptId)} · ${escapeHtml(model.selection)}${match}</text><text x="${x}" y="92" class="coord-label">${escapeHtml(model.chromosome)}:${fmt(model.start)}</text><text x="${x+width}" y="92" text-anchor="end" class="coord-label">${escapeHtml(model.chromosome)}:${fmt(model.end)}</text><line x1="${x}" y1="${baseY}" x2="${x+width}" y2="${baseY}" stroke="#607885" stroke-width="2"/>${exons}<text x="${x+width/2}" y="148" text-anchor="middle" fill="white" font-size="18">${arrow}</text><line x1="${breakX}" y1="105" x2="${breakX}" y2="174" stroke="#ff5b57" stroke-width="2" stroke-dasharray="4 3"/><text x="${breakX}" y="194" text-anchor="middle" class="break-label">${fmt(breakpoint)} breakpoint</text>`};
}

function fusionDiagram(pair,bp,models){
  const left=genePanel(models[pair.leftGene],bp.leftPos,70,330,'#3157c8'),right=genePanel(models[pair.rightGene],bp.rightPos,520,330,'#b13c18');
  return `<div class="fusion-diagram"><svg viewBox="0 0 920 235" role="img" aria-label="${escapeHtml(pair.leftGene)}到${escapeHtml(pair.rightGene)}的融合转录本结构"><defs><marker id="fusion-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#20a44a"/></marker></defs><text x="460" y="18" text-anchor="middle" class="diagram-title">Canonical transcripts and fusion breakpoint</text>${left.svg}${right.svg}<path d="M ${left.breakX} 108 C ${left.breakX} 66, ${right.breakX} 66, ${right.breakX} 108" fill="none" stroke="#20a44a" stroke-width="3" marker-end="url(#fusion-arrow)"/><text x="460" y="222" text-anchor="middle" class="fusion-caption">${escapeHtml(pair.leftGene)} → ${escapeHtml(pair.rightGene)} · introns compressed to 1%</text></svg></div>`;
}

function renderDetailPage(pair,detail,bpIndex=0,isoIndex=0){
  const breakpoints=detail.breakpointDetails||[];if(!breakpoints.length){$('detailContent').innerHTML='<p class="empty">没有结构详情。</p>';return}
  bpIndex=Math.max(0,Math.min(bpIndex,breakpoints.length-1));const bp=breakpoints[bpIndex],isoforms=bp.isoforms||[];isoIndex=Math.max(0,Math.min(isoIndex,Math.max(0,isoforms.length-1)));const iso=isoforms[isoIndex];
  const obsHtml=(detail.observations||[]).slice(0,12).map(o=>`<div class="obs-item"><strong>${escapeHtml(o.sampleId)}</strong><div>${escapeHtml(o.cellLine||'—')} · ${escapeHtml(o.cancer||'—')}</div><div class="muted">${escapeHtml(o.platform||'平台未记录')} · ${fmt(o.reads)} reads</div></div>`).join('');
  const isoHtml=iso?`<div class="selected-isoform"><div class="iso-head"><strong>Isoform ${isoIndex+1} / ${isoforms.length}</strong><span>${escapeHtml(iso.spliceType)} · ${fmt(iso.supportReads)} reads</span></div><details><summary>查看标准化junction chain</summary><div class="mono muted chain-text">${escapeHtml(iso.junctionChain||'无内部junction chain')}</div></details></div>`:'<p class="muted">该断点无isoform详情。</p>';
  $('detailContent').innerHTML=`<div class="detail-stats"><div><span>癌细胞系</span><strong>${fmt(pair.cancerCellLines)}</strong></div><div><span>支持 reads</span><strong>${fmt(pair.cancerReads)}</strong></div><div><span>Breakpoints</span><strong>${fmt(pair.breakpoints)}</strong></div><div><span>Isoforms</span><strong>${fmt(pair.isoforms)}</strong></div></div><section class="detail-block"><div class="detail-nav"><button id="prevBreakpoint" type="button">← 上一个断点</button><strong>Breakpoint ${bpIndex+1} / ${breakpoints.length}</strong><button id="nextBreakpoint" type="button">下一个断点 →</button></div><div class="breakpoint-summary mono">${escapeHtml(bp.leftChr)}:${fmt(bp.leftPos)}:${escapeHtml(bp.leftStrand)} ↔ ${escapeHtml(bp.rightChr)}:${fmt(bp.rightPos)}:${escapeHtml(bp.rightStrand)} · ${fmt(bp.supportReads)} reads</div>${fusionDiagram(pair,bp,detail.geneModels||{})}<div class="detail-nav iso-nav"><button id="prevIsoform" type="button">← 上一个isoform</button><strong>Isoform ${isoforms.length?isoIndex+1:0} / ${isoforms.length}</strong><button id="nextIsoform" type="button">下一个isoform →</button></div>${isoHtml}</section><section class="detail-block"><h3>证据来源</h3><div class="obs-grid">${obsHtml}</div>${(detail.observations||[]).length>12?'<p class="muted">仅显示支持度最高的12条记录。</p>':''}</section>`;
  $('prevBreakpoint').disabled=bpIndex===0;$('nextBreakpoint').disabled=bpIndex===breakpoints.length-1;$('prevIsoform').disabled=isoIndex===0;$('nextIsoform').disabled=!isoforms.length||isoIndex===isoforms.length-1;
  $('prevBreakpoint').onclick=()=>renderDetailPage(pair,detail,bpIndex-1,0);$('nextBreakpoint').onclick=()=>renderDetailPage(pair,detail,bpIndex+1,0);$('prevIsoform').onclick=()=>renderDetailPage(pair,detail,bpIndex,isoIndex-1);$('nextIsoform').onclick=()=>renderDetailPage(pair,detail,bpIndex,isoIndex+1);
}

async function openDetail(id){
  const pair=state.data.genePairs.find(x=>x.id===id);if(!pair)return;$('detailTitle').textContent=`${pair.leftGene} — ${pair.rightGene}`;$('detailContent').innerHTML='<p class="empty">正在载入结构注释…</p>';$('detailDialog').showModal();
  try{const detail=await loadDetail(id);if(!detail)throw new Error('Detail not found');renderDetailPage(pair,detail)}catch(error){$('detailContent').innerHTML='<p class="empty">结构详情载入失败，请刷新后重试。</p>';console.error(error)}
}

function toast(message){const node=$('toast');node.textContent=message;node.classList.add('show');setTimeout(()=>node.classList.remove('show'),1800)}
['searchInput','minCellLines','sortBy'].forEach(id=>$(id).addEventListener(id==='searchInput'?'input':'change',applyFilters));
$('prevPage').addEventListener('click',()=>{state.page--;renderTable()});$('nextPage').addEventListener('click',()=>{state.page++;renderTable()});
$('closeDialog').addEventListener('click',()=>$('detailDialog').close());$('detailDialog').addEventListener('click',event=>{if(event.target===$('detailDialog'))$('detailDialog').close()});
$('themeButton').addEventListener('click',()=>{const root=document.documentElement,next=root.dataset.theme==='light'?'dark':'light';root.dataset.theme=next;localStorage.setItem('fusion-theme',next);toast(next==='light'?'已切换浅色模式':'已切换深色模式')});
document.addEventListener('keydown',event=>{if(event.key==='/'&&document.activeElement.tagName!=='INPUT'){event.preventDefault();$('searchInput').focus()}if(event.key==='Escape'&&$('detailDialog').open)$('detailDialog').close()});
document.documentElement.dataset.theme=localStorage.getItem('fusion-theme')||'dark';loadData();
