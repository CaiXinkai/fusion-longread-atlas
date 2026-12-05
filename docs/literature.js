(() => {
  const state = {lang: localStorage.getItem('fusion-language') || 'en', page: 1, pageSize: 12, total: 0};
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? '').replace(/[&<>'"]/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char]));
  const text = {
    en: {eyebrow:'LITERATURE FUSION KNOWLEDGE',title:'Search fusion evidence collected from publications',lead:'This catalogue is separate from the long-read Atlas. Open a fusion to inspect its source-grounded literature evidence on a dedicated page.',boundary:'Literature-only evidence. Cancer, pathway and drug labels are source-grounded context metadata; they do not establish causality or treatment benefit.',fusion:'Fusion name',cancer:'Cancer context',pathway:'Pathway',drug:'Drug / therapeutic context',search:'Search',loading:'Loading literature fusion catalogue…',unavailable:'The literature knowledge graph is temporarily unavailable.',noResults:'No normalized literature fusion matches the current filters.',results:'Literature fusions',papers:'papers',claims:'evidence claims',view:'Open literature evidence',previous:'Previous',next:'Next',page:'Page',of:'of'},
    zh: {eyebrow:'文献融合知识库',title:'检索文献中收集的融合证据',lead:'该目录与三代测序 Atlas 独立；每个融合均在单独详情页展示可追溯的文献证据。',boundary:'仅文献证据。癌种、通路和药物标签是有来源的背景元数据，不代表因果结论或治疗获益。',fusion:'融合名称',cancer:'癌种背景',pathway:'通路',drug:'药物 / 治疗背景',search:'检索',loading:'正在加载文献融合目录…',unavailable:'文献知识图谱暂时不可用。',noResults:'当前筛选条件下没有匹配的规范化文献融合。',results:'文献融合',papers:'篇论文',claims:'条证据 Claim',view:'查看文献证据',previous:'上一页',next:'下一页',page:'第',of:'/'}
  };
  const navText = {
    en: {'index.html':'Home','statistics.html':'Statistics','explorer.html':'Sequence search','literature.html':'Literature knowledge','expression.html':'Isoform expression','genome-browser.html':'Genome browser','tools.html':'Sequence tools⌄','agent.html':'Ask Agent'},
    zh: {'index.html':'首页','statistics.html':'统计','explorer.html':'序列检索','literature.html':'文献知识库','expression.html':'异构体表达','genome-browser.html':'基因组浏览器','tools.html':'序列工具⌄','agent.html':'智能问答'}
  };
  // Curated display names only: original paper text is deliberately never
  // machine-translated, whereas normalized context labels can be localized.
  const zhTerms = {
    'chronic myeloid leukemia':'慢性髓系白血病','leukemia':'白血病','lymphoma':'淋巴瘤',
    'ewing sarcoma':'尤文肉瘤','rhabdomyosarcoma':'横纹肌肉瘤','alveolar rhabdomyosarcoma':'腺泡状横纹肌肉瘤','sarcoma':'肉瘤','melanoma':'黑色素瘤',
    'lung cancer':'肺癌','lung adenocarcinoma':'肺腺癌','non-small cell lung cancer':'非小细胞肺癌','colorectal cancer':'结直肠癌','colon cancer':'结肠癌','breast cancer':'乳腺癌','prostate cancer':'前列腺癌','thyroid cancer':'甲状腺癌','cervical cancer':'宫颈癌','head and neck cancer':'头颈部癌','renal cancer':'肾癌','gastric cancer':'胃癌','gastric':'胃部肿瘤','cervical pnet':'宫颈原始神经外胚层肿瘤',
    'schwannoma':'神经鞘瘤','small intestinal adenocarcinoma':'小肠腺癌','liver cancer':'肝癌','biliary tract cancer':'胆道癌','pancreatic carcinoma':'胰腺癌','cholangiocarcinoma':'胆管癌',
    'chemotherapy':'化疗','radiotherapy':'放疗','crizotinib':'克唑替尼','alectinib':'阿来替尼','ceritinib':'色瑞替尼','brigatinib':'布加替尼','lorlatinib':'劳拉替尼','imatinib':'伊马替尼','nilotinib':'尼洛替尼','dasatinib':'达沙替尼','osimertinib':'奥希替尼','gefitinib':'吉非替尼','erlotinib':'厄洛替尼','pembrolizumab':'帕博利珠单抗'
  };
  const zhPathways = {'ras/mapk signaling pathway':'RAS/MAPK 信号通路','mapk pathway':'MAPK 通路','jak-stat signaling pathway':'JAK-STAT 信号通路','wnt/β-catenin pathway':'Wnt/β-连环蛋白通路','alk signaling pathway':'ALK 信号通路','met signaling pathway':'MET 信号通路','pi3k/akt signaling pathway':'PI3K/AKT 信号通路','egfr signaling pathway':'EGFR 信号通路','rhoa-mkl1-srf signaling pathway':'RhoA-MKL1-SRF 信号通路'};
  const zhDirections = {activated:'激活',inhibited:'抑制','regulation direction unclear':'调控方向不明'};
  const t = (key) => text[state.lang][key] || key;
  function localized(value, kind = 'term') {
    const source = String(value || '').trim();
    if (state.lang !== 'zh' || !source) return source;
    if (kind === 'pathway') {
      const match = source.match(/^(.*) \((activated|inhibited|regulation direction unclear)\)$/i);
      const base = (match ? match[1] : source).trim();
      const pathway = base.toLowerCase();
      const direction = match && zhDirections[match[2].toLowerCase()];
      const label = zhPathways[pathway] || zhTerms[pathway]
        || base.replace(/\bsignaling\s+pathway$/i, '信号通路').replace(/\bpathway$/i, '通路');
      return direction ? `${label}（${direction}）` : label;
    }
    return zhTerms[source.toLowerCase()] || source;
  }
  const tags = (items, kind) => (items || []).length ? `<div class="literature-tags">${items.slice(0, 4).map((item) => `<span>${esc(localized(item, kind))}</span>`).join('')}</div>` : '';
  const filters = () => ({query:$('literatureQuery').value.trim(),cancer:$('literatureCancer').value.trim(),pathway:$('literaturePathway').value.trim(),drug:$('literatureDrug').value.trim()});
  function renderLanguage() {
    document.documentElement.lang = state.lang === 'zh' ? 'zh-Hans' : 'en'; $('langButton').textContent = state.lang === 'en' ? '中文' : 'EN';
    document.querySelectorAll('.topbar nav > a, .topbar nav .nav-tools > a').forEach((link) => { const label=navText[state.lang][link.getAttribute('href')]; if(label) link.textContent=label; });
    $('literatureEyebrow').textContent=t('eyebrow'); $('literatureTitle').textContent=t('title'); $('literatureLead').textContent=t('lead'); $('literatureBoundary').textContent=t('boundary');
    $('labelFusion').textContent=t('fusion'); $('labelCancer').textContent=t('cancer'); $('labelPathway').textContent=t('pathway'); $('labelDrug').textContent=t('drug'); $('literatureSearchButton').textContent=t('search'); $('literatureResultsTitle').textContent=t('results'); $('literaturePrev').textContent=t('previous'); $('literatureNext').textContent=t('next');
    $('literatureQuery').placeholder=state.lang==='zh'?'例如 EML4--ALK':'e.g. EML4--ALK';
    $('literatureCancer').placeholder=state.lang==='zh'?'例如 肺癌':'e.g. lung';
    $('literaturePathway').placeholder=state.lang==='zh'?'例如 ALK 信号通路':'e.g. ALK signaling';
    $('literatureDrug').placeholder=state.lang==='zh'?'例如 克唑替尼':'e.g. crizotinib';
    document.title=state.lang==='zh'?'文献知识库 · FileDB':'Literature knowledge · FileDB';
  }
  function renderPagination() { const pages=Math.max(1,Math.ceil(state.total/state.pageSize)); $('literatureResultCount').textContent=`${state.total} ${t('results').toLowerCase()}`; $('literaturePage').textContent=`${t('page')} ${state.page} ${t('of')} ${pages}`; $('literaturePrev').disabled=state.page<=1; $('literatureNext').disabled=state.page>=pages; }
  function renderRows(rows) {
    if (!rows.length) { $('literatureRows').innerHTML=`<p class="empty">${esc(t('noResults'))}</p>`; return; }
    $('literatureRows').innerHTML=rows.map((row) => `<a class="literature-row" href="literature-fusion.html?id=${encodeURIComponent(row.gene_pair_id)}"><strong>${esc(row.fusion_name || row.gene_pair_id)}</strong><small>${Number(row.article_count || 0)} ${esc(t('papers'))} · ${Number(row.evidence_count || 0)} ${esc(t('claims'))}</small>${tags(row.cancers, 'cancer')}${tags(row.pathways, 'pathway')}${tags(row.drugs, 'drug')}<span class="literature-open">${esc(t('view'))}</span></a>`).join('');
  }
  async function loadList() {
    const params=new URLSearchParams({...filters(),limit:String(state.pageSize),offset:String((state.page-1)*state.pageSize)}); $('literatureStatus').textContent=t('loading');
    try { const response=await fetch(`/api/literature-fusions?${params}`,{cache:'no-store'}); if(!response.ok)throw new Error(String(response.status)); const data=await response.json(); state.total=Number(data.total || 0); renderRows(data.fusions || []); renderPagination(); $('literatureStatus').textContent=data.total ? '' : t('noResults'); }
    catch { state.total=0; $('literatureRows').innerHTML=''; renderPagination(); $('literatureStatus').textContent=t('unavailable'); }
  }
  document.addEventListener('DOMContentLoaded', () => {
    document.documentElement.dataset.theme=localStorage.getItem('fusion-theme') || 'dark'; document.title=document.title.replace('Pan-Cancer Fusion RNA Isoform Atlas','FileDB'); document.querySelectorAll('.brand strong').forEach((item)=>{item.textContent='FileDB';}); document.querySelectorAll('.brand-logo').forEach((item)=>{item.src='file-db-logo.png?v=20261202';}); renderLanguage();
    $('themeButton').addEventListener('click',()=>{const next=document.documentElement.dataset.theme==='light'?'dark':'light';document.documentElement.dataset.theme=next;localStorage.setItem('fusion-theme',next);});
    $('langButton').addEventListener('click',()=>{state.lang=state.lang==='en'?'zh':'en';localStorage.setItem('fusion-language',state.lang);renderLanguage();loadList();});
    $('literatureFilters').addEventListener('submit',(event)=>{event.preventDefault();state.page=1;loadList();}); $('literaturePrev').addEventListener('click',()=>{if(state.page>1){state.page--;loadList();}}); $('literatureNext').addEventListener('click',()=>{if(state.page<Math.ceil(state.total/state.pageSize)){state.page++;loadList();}}); loadList();
  });
})();
