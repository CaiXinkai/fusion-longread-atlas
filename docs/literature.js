(() => {
  const state = { lang: localStorage.getItem('fusion-language') || 'en', page: 1, pageSize: 12, total: 0 };
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? '').replace(/[&<>'"]/g, (char) => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', "'":'&#39;', '"':'&quot;' }[char]));
  const text = {
    en: { eyebrow:'LITERATURE FUSION KNOWLEDGE', title:'Search fusion evidence collected from publications', lead:'This catalogue is separate from the long-read Atlas. Open a fusion to inspect its source-grounded literature evidence on a dedicated page.', boundary:'Literature-only evidence. Cancer, pathway and drug labels are source-grounded context metadata; they do not establish causality or treatment benefit.', fusion:'Fusion name', cancer:'Cancer context', pathway:'Pathway', drug:'Drug / therapeutic context', search:'Search', loading:'Loading literature fusion catalogue…', unavailable:'The literature knowledge graph is temporarily unavailable.', noResults:'No normalized literature fusion matches the current filters.', results:'Literature fusions', papers:'papers', claims:'evidence claims', view:'Open literature evidence', previous:'Previous', next:'Next', page:'Page', of:'of' },
    zh: { eyebrow:'文献融合知识库', title:'检索文献中收集的融合证据', lead:'该目录与三代测序 Atlas 独立；每个融合均在单独详情页展示可追溯的文献证据。', boundary:'仅文献证据。癌种、通路和药物标签是有来源的背景元数据，不代表因果结论或治疗获益。', fusion:'融合名称', cancer:'癌种背景', pathway:'通路', drug:'药物 / 治疗背景', search:'检索', loading:'正在加载文献融合目录…', unavailable:'文献知识图谱暂时不可用。', noResults:'当前筛选条件下没有匹配的规范化文献融合。', results:'文献融合', papers:'篇论文', claims:'条证据 Claim', view:'查看文献证据', previous:'上一页', next:'下一页', page:'第', of:'/' }
  };
  const t = (key) => text[state.lang][key] || key;
  const tags = (items) => (items && items.length) ? `<div class="literature-tags">${items.slice(0, 4).map((item) => `<span>${esc(item)}</span>`).join('')}</div>` : '';
  const filters = () => ({ query:$('literatureQuery').value.trim(), cancer:$('literatureCancer').value.trim(), pathway:$('literaturePathway').value.trim(), drug:$('literatureDrug').value.trim() });
  function renderLanguage() {
    document.documentElement.lang=state.lang==='zh'?'zh-Hans':'en'; $('langButton').textContent=state.lang==='en'?'中文':'EN';
    $('literatureEyebrow').textContent=t('eyebrow'); $('literatureTitle').textContent=t('title'); $('literatureLead').textContent=t('lead'); $('literatureBoundary').textContent=t('boundary');
    $('labelFusion').textContent=t('fusion'); $('labelCancer').textContent=t('cancer'); $('labelPathway').textContent=t('pathway'); $('labelDrug').textContent=t('drug'); $('literatureSearchButton').textContent=t('search'); $('literatureResultsTitle').textContent=t('results'); $('literaturePrev').textContent=t('previous'); $('literatureNext').textContent=t('next');
  }
  function renderPagination() { const pages=Math.max(1,Math.ceil(state.total/state.pageSize)); $('literatureResultCount').textContent=`${state.total} ${t('results').toLowerCase()}`; $('literaturePage').textContent=`${t('page')} ${state.page} ${t('of')} ${pages}`; $('literaturePrev').disabled=state.page<=1; $('literatureNext').disabled=state.page>=pages; }
  function renderRows(rows) {
    if (!rows.length) { $('literatureRows').innerHTML=`<p class="empty">${esc(t('noResults'))}</p>`; return; }
    $('literatureRows').innerHTML=rows.map((row) => `<a class="literature-row" href="literature-fusion.html?id=${encodeURIComponent(row.gene_pair_id)}"><strong>${esc(row.fusion_name || row.gene_pair_id)}</strong><small>${Number(row.article_count||0)} ${esc(t('papers'))} · ${Number(row.evidence_count||0)} ${esc(t('claims'))}</small>${tags(row.cancers)}${tags(row.pathways)}${tags(row.drugs)}<span class="literature-open">${esc(t('view'))}</span></a>`).join('');
  }
  async function loadList() {
    const params=new URLSearchParams({...filters(),limit:String(state.pageSize),offset:String((state.page-1)*state.pageSize)}); $('literatureStatus').textContent=t('loading');
    try { const response=await fetch(`/api/literature-fusions?${params}`,{cache:'no-store'}); if(!response.ok)throw new Error(String(response.status)); const data=await response.json(); state.total=Number(data.total||0); renderRows(data.fusions||[]); renderPagination(); $('literatureStatus').textContent=data.total?'':t('noResults'); } catch { state.total=0; $('literatureRows').innerHTML=''; renderPagination(); $('literatureStatus').textContent=t('unavailable'); }
  }
  document.addEventListener('DOMContentLoaded', () => {
    document.documentElement.dataset.theme=localStorage.getItem('fusion-theme')||'dark'; renderLanguage();
    $('themeButton').addEventListener('click',()=>{const next=document.documentElement.dataset.theme==='light'?'dark':'light';document.documentElement.dataset.theme=next;localStorage.setItem('fusion-theme',next);});
    $('langButton').addEventListener('click',()=>{state.lang=state.lang==='en'?'zh':'en';localStorage.setItem('fusion-language',state.lang);renderLanguage();loadList();});
    $('literatureFilters').addEventListener('submit',(event)=>{event.preventDefault();state.page=1;loadList();});
    $('literaturePrev').addEventListener('click',()=>{if(state.page>1){state.page--;loadList();}}); $('literatureNext').addEventListener('click',()=>{if(state.page<Math.ceil(state.total/state.pageSize)){state.page++;loadList();}}); loadList();
  });
})();
