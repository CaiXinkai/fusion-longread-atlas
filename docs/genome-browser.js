'use strict';
const $=id=>document.getElementById(id);
const lang=localStorage.getItem('fusion-language')||'en';
const copy={en:{home:'Home',statistics:'Statistics',literature:'Literature knowledge',agent:'Ask Agent',explorer:'Sequence search',expression:'Isoform expression',tools:'Sequence tools⌄',blast:'Nucleotide BLAST',primer:'Primer design',genomeBrowser:'Genome browser',browserEyebrow:'FUSION EVIDENCE',browserTitle:'Fusion genome browser',browserLead:'Inspect real long-read alignments at both parental loci with JBrowse 2. This lightweight prototype publishes only fusion-candidate reads from one validated example.',example:'Example',cleanReads:'Clean supporting reads',candidateOnly:'fusion-candidate subset',modalReads:'Dominant-chain reads',identity:'Median alignment identity',scopeTitle:'Prototype scope',scopeText:'The alignment track contains only reads whose identifiers belong to EML4–ALK in SRR30947497. It is evidence for fusion structure, not a whole-transcriptome coverage track.',resetLoci:'Reset both loci',fivePrimePartner:'5′ partner',threePrimePartner:'3′ partner',focusBreakpoint:'Focus breakpoint',readingTitle:'How to read this view',readingOne:'<strong>Reference:</strong> JBrowse 2 uses the server-pinned GRCh38 FASTA. Coordinates are genomic, 1-based in labels.',readingTwo:'<strong>Long-read alignments:</strong> split or supplementary segments connect the same read across the two partner loci.',readingThree:'<strong>Boundary:</strong> absence of coverage outside this fusion cannot be interpreted as absence of transcription because non-candidate reads were intentionally excluded.',loading:'Loading JBrowse 2, GRCh38 and published alignment tracks…',ready:'Both JBrowse 2 genomic views are ready.',failed:'Genome browser could not be loaded: '},zh:{home:'首页',statistics:'统计',literature:'文献知识库',agent:'智能问答',explorer:'序列检索',expression:'异构体表达',tools:'序列工具⌄',blast:'核酸 BLAST',primer:'引物设计',genomeBrowser:'基因组浏览器',browserEyebrow:'融合证据',browserTitle:'融合基因组浏览器',browserLead:'使用 JBrowse 2 在两个亲本基因座查看真实长读长比对。本轻量原型仅发布一个已验证样例的融合候选 reads。',example:'示例',cleanReads:'Clean 支持 reads',candidateOnly:'仅融合候选子集',modalReads:'主导链 reads',identity:'中位比对一致性',scopeTitle:'原型范围',scopeText:'比对轨道仅包含 SRR30947497 中标识为 EML4–ALK 的 reads。它用于展示融合结构证据，不是全转录组覆盖轨道。',resetLoci:'重置两个基因座',fivePrimePartner:'5′ 亲本',threePrimePartner:'3′ 亲本',focusBreakpoint:'聚焦断点',readingTitle:'如何阅读',readingOne:'<strong>参考序列：</strong>JBrowse 2 使用服务器固定版本的 GRCh38 FASTA；标签中的基因组坐标按 1-based 表示。',readingTwo:'<strong>长读长比对：</strong>同一 read 的 split 或 supplementary 片段可分别落在两个亲本基因座。',readingThree:'<strong>边界：</strong>由于非候选 reads 被有意排除，融合区域外没有覆盖不能解释为没有转录。',loading:'正在加载 JBrowse 2、GRCh38 与已发布比对轨道…',ready:'两个 JBrowse 2 基因组视图均已就绪。',failed:'基因组浏览器加载失败：'}};
const zh = lang === 'zh';
const labels = {
  browserLead: ['Search published isoforms and inspect their genomic breakpoints in JBrowse 2.', '检索已发布异构体，并在 JBrowse 2 查看基因组断点。'],
  atlasSearch: ['ATLAS SEARCH', '图谱检索'],
  searchTitle: ['Find an isoform', '查找异构体'],
  searchHelp: ['Search by fusion, gene, ID or genomic breakpoint.', '可按融合名、基因、ID 或基因组断点检索。'],
  searchLabel: ['Search all isoforms', '检索全部异构体'],
  selectedIsoform: ['Selected isoform', '当前异构体'],
  junction: ['RNA junction', 'RNA 断点'],
  sequenceLength: ['Sequence length', '序列长度'],
  supportReads: ['Representative sample support reads', '代表样本支持 reads'],
  spliceClass: ['Splice class', '剪接类型'],
  openFusion: ['Open fusion record →', '打开融合记录 →'],
  scopeTitle: ['Evidence scope', '证据范围'],
  readingTwo: ['<strong>Structure:</strong> reconstructed RNA blocks are shown for the selected sample.', '<strong>重构结构：</strong>展示所选样本的重构 RNA 区块。'],
  readingThree: ['<strong>Alignments:</strong> where available, BAM tracks contain fusion candidate reads. Counts in the evidence note are specific to the selected isoform.', '<strong>比对轨道：</strong>有 BAM 时展示融合候选 reads。证据说明中的匹配数量对应当前异构体。']
};
const t = key => labels[key]?.[zh ? 1 : 0] || (copy[lang] || copy.en)[key] || key;
const roots={};
let meta;
function applyUi(){document.documentElement.lang=lang==='zh'?'zh-CN':'en';document.documentElement.dataset.theme=localStorage.getItem('fusion-theme')||'dark';document.querySelectorAll('[data-i18n]').forEach(node=>{const value=t(node.dataset.i18n);if(value.includes('<strong>'))node.innerHTML=value;else node.textContent=value});$('langButton').textContent=lang==='en'?'中文':'EN';$('langButton').onclick=()=>{localStorage.setItem('fusion-language',lang==='en'?'zh':'en');location.reload()};$('themeButton').onclick=()=>{const next=document.documentElement.dataset.theme==='light'?'dark':'light';document.documentElement.dataset.theme=next;localStorage.setItem('fusion-theme',next)}}
function assemblyConfig(){return{name:'GRCh38',aliases:['hg38'],sequence:{type:'ReferenceSequenceTrack',trackId:'GRCh38-ReferenceSequenceTrack',adapter:{type:'IndexedFastaAdapter',fastaLocation:{uri:'/api/genome/reference.fa',locationType:'UriLocation'},faiLocation:{uri:'/api/genome/reference.fa.fai',locationType:'UriLocation'}}}}}
function trackConfig(item) {
  const uri = item.batchTrack
    ? 'data/genome-browser/sample-bams-v2/'+item.batchTrack.file
    : 'data/genome-browser/SRR30947497.EML4-ALK.hg38.bam';
  return [{
    type: 'AlignmentsTrack', trackId: 'fusion-candidate-alignments',
    name: item.sampleId+' · '+item.fusion.replace('--', '–')+' · candidate reads',
    assemblyNames: ['GRCh38'], category: ['Fusion evidence'],
    adapter: {
      type: 'BamAdapter', bamLocation: {uri, locationType: 'UriLocation'},
      index: {indexType: 'BAI', location: {uri: uri+'.bai', locationType: 'UriLocation'}}
    }
  }];
}

const hasBam = item => item.bam === true;
const status = (en, cn) => zh ? cn : en;
let selected, catalog, searchIndex, contigs, page = 0;
let cluster, samplePicker, sampleSelect, evidenceSections;
const pageSize = 15;
const normalize = value => String(value ?? '').toLowerCase().replace(/[–—|]/g, '--').replace(/,/g, '');

function partsFor(item) {
  const genes = item.pairId.split('|');
  const junction = /^(chr[^:]+):(\d+):([+-])->(chr[^:]+):(\d+):([+-])$/.exec(item.rnaFusionJunction || '');
  if (!junction) return [];
  return [1, 4].map((i, side) => ({gene: genes[side], chr: junction[i], pos: Number(junction[i+1]), strand: junction[i+2]}));
}

function draw(narrow = false, onlySide) {
  const api = window.JBrowseReactLinearGenomeView;
  const parts = partsFor(selected);
  const bam = hasBam(selected);
  for (const [index, side] of ['left', 'right'].entries()) {
    if (onlySide && side !== onlySide) continue;
    const part = parts[index];
    const host = $(side+'Browser');
    const length = part && contigs.get(part.chr);
    $(side+'Gene').textContent = part?.gene || selected.pairId.split('|')[index] || '—';
    $(side+'Coordinate').textContent = part ? part.chr+':'+part.pos.toLocaleString()+' ('+part.strand+')' : '—';
    const canRender = Boolean(api?.createRoot && length && part.pos > 0 && part.pos <= length);
    document.querySelector('[data-locus="'+side+'"]').disabled = !canRender;
    if (!canRender) {
      roots[side]?.unmount();
      delete roots[side];
      host.textContent = status('Reference view unavailable for this locus.', '此基因座的参考视图暂不可用。');
      continue;
    }
    if (!roots[side]) {
      host.replaceChildren();
      roots[side] = api.createRoot(host);
    }
    const radius = narrow ? 5000 : 15000;
    const loc = bam && !selected.batchTrack && !narrow ? meta[side].locus.replace('-', '..') :
      part.chr+':'+Math.max(1, part.pos-radius)+'..'+Math.min(length, part.pos+radius);
    const tracks = bam ? trackConfig(selected) : [];
    const view = {
      loc,
      tracks: bam ? ['fusion-candidate-alignments'] : ['GRCh38-ReferenceSequenceTrack'],
      highlight: [part.chr+':'+part.pos+'..'+part.pos]
    };
    roots[side].render(api.React.createElement(api.LinearGenomeView, {
      key: selected.id+'|'+selected.sampleId+'|'+loc, assembly: assemblyConfig(), tracks, view,
      height: '460px', disableAddTracks: true
    }));
  }
}

function setEvidenceVisible(visible) {
  for (const section of evidenceSections) section.hidden = !visible;
  if (!visible) {
    for (const side of ['left', 'right']) {
      roots[side]?.unmount();
      delete roots[side];
    }
    selected = null;
  }
}

function chooseCluster(item, sampleId = '') {
  cluster = item;
  setEvidenceVisible(false);
  $('isoformResults').hidden = true;
  $('isoformSearch').value = item.fusion.replace('--', '–');
  samplePicker.hidden = false;
  samplePicker.querySelector('strong').textContent = item.fusion.replace('--', '–') +
    ' · ' + item.samples.length + status(' samples', ' 个样本');
  sampleSelect.replaceChildren(new Option(status('Select a sample', '请选择样本'), ''));
  for (const sample of item.samples) {
    sampleSelect.add(new Option(sample.sampleId + (sample.bam ? ' · BAM' : ''), sample.sampleId));
  }
  const url = new URL(location.href);
  url.searchParams.set('isoform', item.id);
  url.searchParams.delete('sample');
  url.searchParams.delete('record');
  history.replaceState(null, '', url);
  if (item.samples.some(sample => sample.sampleId === sampleId)) {
    sampleSelect.value = sampleId;
    sampleSelect.onchange();
  } else sampleSelect.focus();
}

function drawStructure(item) {
  const parts = partsFor(item);
  for (const [index, side] of ['left', 'right'].entries()) {
    const host = $(side+'Browser');
    let track = host.parentElement.querySelector('.reconstruction-track');
    if (!track) {
      track = document.createElement('section');
      track.className = 'reconstruction-track';
      host.before(track);
    }
    const chromosome = parts[index]?.chr || '';
    const blocks = item.blocks[index].map(([start, end]) => ({start, end}));
    const label = document.createElement('strong');
    label.textContent = status('Reconstructed RNA blocks', '重构 RNA 区块') + ' · ' + blocks.length;
    track.replaceChildren(label);
    if (!blocks.length) continue;
    const ordered = [...blocks].sort((a, b) => a.start-b.start);
    const start = ordered[0].start;
    const end = Math.max(...ordered.map(block => block.end));
    const span = Math.max(1, end-start+1);
    const line = document.createElement('div');
    line.className = 'reconstruction-line';
    for (const block of ordered) {
      const mark = document.createElement('span');
      mark.style.left = 100*(block.start-start)/span+'%';
      mark.style.width = 100*(block.end-block.start+1)/span+'%';
      mark.title = chromosome+':'+block.start+'–'+block.end;
      line.append(mark);
    }
    const range = document.createElement('small');
    range.textContent = chromosome+':'+start.toLocaleString()+'–'+end.toLocaleString();
    track.append(line, range);
  }
}

function select(item, updateUrl = true) {
  selected = item;
  const bam = hasBam(item);
  $('fusionName').textContent = item.fusion.replace('--', '–');
  $('sequenceId').textContent = item.sequenceId || item.id;
  let identity = $('clusterIdentity');
  if (!identity) {
    identity = document.createElement('details');
    identity.id = 'clusterIdentity';
    document.querySelector('.selected-isoform').append(identity);
  }
  const summary = document.createElement('summary');
  summary.textContent = status('Database isoform ID and sample membership', '数据库异构体 ID 与成员样本');
  const databaseId = document.createElement('p');
  const key = document.createElement('code');
  key.textContent = item.id;
  key.style.overflowWrap = 'anywhere';
  databaseId.append(status('Database isoform ID · ', '数据库异构体 ID · '), key);
  const members = document.createElement('p');
  members.textContent = status('Member samples · ', '成员样本 · ') + item.sampleIds.join(', ');
  identity.replaceChildren(summary, databaseId, members);
  const sampleRecord = document.createElement('p');
  sampleRecord.textContent = status('Selected sample record · ', '所选样本记录 · ') +
    item.sampleId + (item.sourceId ? ' / ' + item.sourceId : '');
  identity.append(sampleRecord);
  if (bam) {
    const source = document.createElement('p');
    source.textContent = status('Published BAM source · ', '已发布 BAM 的来源记录 · ') +
      item.sampleId + ' / ' + (item.sourceId || meta.isoformId);
    identity.append(source);
  }
  $('junction').textContent = item.rnaFusionJunction || '—';
  $('sequenceLength').textContent = item.length == null ? '—' : item.length.toLocaleString()+' nt';
  $('supportReads').textContent = item.supportReads?.toLocaleString() ?? '—';
  $('spliceClass').textContent = item.spliceType?.replaceAll('_', ' ') || '—';
  $('fusionDetailLink').href = 'fusion.html?id='+encodeURIComponent(item.pairId);
  $('evidenceBadge').textContent = bam ? status('BAM available', '已有 BAM') : status('Reconstructed structure', '重构结构');
  const scope = item.batchTrack ? status(
    'Sample-wide candidate BAM. '+item.batchTrack.reads+' audited reads for this isoform align near both breakpoints.',
    '该 BAM 汇总本样本各融合的候选 reads。其中 '+item.batchTrack.reads+' 条归属于当前异构体的审计通过 reads 在两侧断点附近均有比对。'
  ) : bam ? status(
    'This BAM contains candidate reads from '+item.sampleId+'.',
    '此 BAM 包含 '+item.sampleId+' 的候选 reads。'
  ) : status('No BAM is published for this selection.', '当前记录暂无已发布的 BAM 轨道。');
  $('scopeText').textContent = scope + ' ' + status(
    'Displayed coordinates and sequence are from '+item.sampleId+'.',
    '当前断点和序列信息来自 '+item.sampleId+'。'
  );
  $('isoformResults').hidden = true;
  if (updateUrl) {
    const url = new URL(location.href);
    url.searchParams.set('isoform', item.id);
    url.searchParams.set('sample', item.sampleId);
    url.searchParams.delete('record');
    history.replaceState(null, '', url);
    $('fusionName').focus();
  }
  setEvidenceVisible(true);
  drawStructure(item);
  draw();
}

function showResults() {
  const tokens = normalize($('isoformSearch').value.trim()).split(/\s+/).filter(Boolean);
  const matches = searchIndex.filter(entry => tokens.every(token => entry.label.includes(token)));
  const results = $('isoformResults');
  results.replaceChildren();
  results.hidden = false;
  const count = document.createElement('p');
  count.textContent = matches.length ? (page*pageSize+1)+'–'+Math.min((page+1)*pageSize, matches.length)+' / '+matches.length.toLocaleString() :
    status('No matching isoforms', '没有匹配的异构体');
  results.append(count);
  for (const {item} of matches.slice(page*pageSize, (page+1)*pageSize)) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'isoform-result';
    const name = document.createElement('strong');
    name.textContent = item.fusion.replace('--', '–')+' · '+(item.length ?? '—')+' nt';
    const detail = document.createElement('small');
    detail.textContent = [item.sequenceId, item.rnaFusionJunction, item.sampleId, hasBam(item) && 'BAM'].filter(Boolean).join(' · ');
    button.append(name, detail);
    button.onclick = () => chooseCluster(item);
    results.append(button);
  }
  for (const [step, label] of [[-1, status('Previous', '上一页')], [1, status('Next', '下一页')]]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.disabled = page+step < 0 || (page+step)*pageSize >= matches.length;
    button.onclick = () => { page += step; showResults(); results.querySelector('.isoform-result')?.focus(); };
    if (matches.length > pageSize) results.append(button);
  }
}

async function load(url, format = 'json') {
  const response = await fetch(url);
  if (!response.ok) throw new Error(url+' HTTP '+response.status);
  return response[format]();
}

async function boot() {
  applyUi();
  evidenceSections = [...document.querySelectorAll('.selected-isoform,.browser-notice,.locus-grid,.browser-method')];
  setEvidenceVisible(false);
  samplePicker = document.createElement('section');
  samplePicker.className = 'selected-isoform sample-picker';
  samplePicker.hidden = true;
  const label = document.createElement('label');
  label.textContent = status('Choose a member sample', '选择成员样本');
  const name = document.createElement('strong');
  sampleSelect = document.createElement('select');
  label.append(sampleSelect);
  samplePicker.append(name, label);
  evidenceSections[0].before(samplePicker);
  sampleSelect.onchange = () => {
    const sample = cluster.samples.find(item => item.sampleId === sampleSelect.value);
    if (sample) select({...cluster, ...sample});
    else chooseCluster(cluster);
  };
  $('browserStatus').textContent = t('loading');
  $('isoformSearch').disabled = true;
  let fai, tracks;
  [meta, catalog, fai, tracks] = await Promise.all([
    load('data/genome-browser/prototype.json'),
    load('data/genome-browser/isoforms.json?v=2'),
    load('/api/genome/reference.fa.fai', 'text').catch(() => ''),
    load('data/genome-browser/sample-bams-v2/tracks.json').catch(() => ({}))
  ]);
  for (const item of catalog) {
    for (const sample of item.samples) {
      const track = tracks[item.id]?.[sample.sampleId];
      if (track && /^(?:SRR|ERR|DRR)\d+$/.test(sample.sampleId) && track.file === sample.sampleId+'.bam') {
        sample.batchTrack = track;
        sample.bam = true;
        item.bam = true;
      }
    }
  }
  contigs = new Map(fai.trim().split('\n').map(line => {
    const [name, length] = line.split('\t');
    return [name, Number(length)];
  }));
  searchIndex = catalog.map(item => ({
    item,
    label: normalize([item.fusion, item.pairId, item.sequenceId, item.id, item.rnaFusionJunction,
      ...item.sampleIds, ...item.aliases].filter(Boolean).join(' '))
  }));
  $('browserRelease').textContent = meta.assembly+' · JBrowse 2';
  $('catalogCount').textContent = catalog.length.toLocaleString()+status(' isoforms', ' 个异构体');
  const input = $('isoformSearch');
  input.disabled = false;
  input.oninput = () => { page = 0; showResults(); };
  input.onfocus = showResults;
  input.onclick = () => { if ($('isoformResults').hidden) showResults(); };
  document.addEventListener('click', event => {
    if (!event.target.closest('.isoform-search-control')) $('isoformResults').hidden = true;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !$('isoformResults').hidden) {
      input.focus();
      $('isoformResults').hidden = true;
    }
  });
  document.querySelectorAll('[data-locus]').forEach(button => {
    button.onclick = () => draw(true, button.dataset.locus);
  });
  $('resetLoci').onclick = () => draw();
  const params = new URLSearchParams(location.search);
  const id = params.get('isoform');
  const record = params.get('record');
  const initial = catalog.find(item => (item.sequenceId === id || item.id === id) && (!record || item.id === record));
  if (initial) chooseCluster(initial, params.get('sample'));
  $('browserStatus').textContent = id && !initial ? status('Isoform link not found in this release.', '当前发布中未找到链接指定的异构体。') : '';
}
boot().catch(error => { $('browserStatus').textContent = t('failed')+error.message; });
