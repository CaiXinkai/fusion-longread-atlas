(() => {
  const state = { lang: localStorage.getItem('fusion-language') || 'en', page: 1, pageSize: 25, total: 0, selected: '' };
  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? '').replace(/[&<>'"]/g, (char) => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', "'":'&#39;', '"':'&quot;' }[char]));
  const texts = {
    en: {
      eyebrow:'LITERATURE FUSION KNOWLEDGE', title:'Search fusion evidence collected from publications',
      lead:'This catalogue is separate from the long-read Atlas. It reports normalized fusion entities, source-grounded cancer, pathway and drug evidence, and the originating papers.',
      boundary:'Literature-only evidence · no long-read sample, breakpoint or isoform observations are shown on this page.',
      fusion:'Fusion name', cancer:'Cancer context', pathway:'Pathway', drug:'Drug / therapeutic context', search:'Search',
      loading:'Loading literature fusion catalogue…', unavailable:'The literature knowledge graph is temporarily unavailable.',
      noResults:'No normalized literature fusion matches the current filters.', results:'Literature fusions', papers:'papers', claims:'evidence claims',
      select:'Select a fusion to inspect source-grounded literature evidence.', previous:'Previous', next:'Next', page:'Page', of:'of',
      cancerContext:'Cancer contexts', pathways:'Pathways', drugs:'Drug / therapeutic contexts', sourcePapers:'Source papers', evidence:'Evidence statements',
      noEvidence:'No non-audit evidence statements are available for this fusion.', noPapers:'No source articles are available for this fusion.',
      sourceBound:'Only non-audit, source-grounded claims are displayed. Associations are evidence metadata, not treatment recommendations or causal proof.',
      openDoi:'DOI', openPubmed:'PubMed', evidenceType:'Evidence type', context:'Context'
    },
    zh: {
      eyebrow:'文献融合知识库', title:'检索文献中收集的融合证据',
      lead:'该目录与三代测序 Atlas 独立：展示规范化融合实体、具有来源依据的癌种/通路/药物证据及原始论文。',
      boundary:'仅文献证据 · 本页不展示长读长样本、断点或异构体观察。',
      fusion:'融合名称', cancer:'癌种背景', pathway:'通路', drug:'药物 / 治疗背景', search:'检索',
      loading:'正在加载文献融合目录…', unavailable:'文献知识图谱暂时不可用。',
      noResults:'当前筛选条件下没有匹配的规范化文献融合。', results:'文献融合', papers:'篇论文', claims:'条证据 Claim',
      select:'选择一个融合，查看具有来源依据的文献证据。', previous:'上一页', next:'下一页', page:'第', of:'/',
      cancerContext:'癌种背景', pathways:'相关通路', drugs:'药物 / 治疗背景', sourcePapers:'来源论文', evidence:'证据陈述',
      noEvidence:'该融合暂无可展示的非审计层证据陈述。', noPapers:'该融合暂无来源论文记录。',
      sourceBound:'仅展示非审计层、具有来源依据的 Claim。关联字段是证据元数据，不等同于治疗建议或因果证明。',
      openDoi:'DOI', openPubmed:'PubMed', evidenceType:'证据类型', context:'背景'
    }
  };
  const t = (key) => texts[state.lang][key] || key;
  const tags = (items, empty='—') => (items && items.length) ? `<div class="literature-tags">${items.map((item) => `<span>${esc(item)}</span>`).join('')}</div>` : `<span class="muted">${empty}</span>`;
  const filters = () => ({
    query: $('literatureQuery').value.trim(), cancer: $('literatureCancer').value.trim(),
    pathway: $('literaturePathway').value.trim(), drug: $('literatureDrug').value.trim(),
  });
  const setLanguage = () => {
    document.documentElement.lang = state.lang === 'zh' ? 'zh-Hans' : 'en';
    $('langButton').textContent = state.lang === 'en' ? '中文' : 'EN';
    $('literatureEyebrow').textContent=t('eyebrow'); $('literatureTitle').textContent=t('title'); $('literatureLead').textContent=t('lead');
    $('literatureBoundary').textContent=t('boundary'); $('labelFusion').textContent=t('fusion'); $('labelCancer').textContent=t('cancer'); $('labelPathway').textContent=t('pathway'); $('labelDrug').textContent=t('drug'); $('literatureSearchButton').textContent=t('search'); $('literatureResultsTitle').textContent=t('results');
    $('literaturePrev').textContent=t('previous'); $('literatureNext').textContent=t('next');
  };
  const setTheme = () => { const next=document.documentElement.dataset.theme==='light'?'dark':'light'; document.documentElement.dataset.theme=next; localStorage.setItem('fusion-theme',next); };
  const setUrl = (id='') => { const url=new URL(location.href); id ? url.searchParams.set('fusion',id) : url.searchParams.delete('fusion'); history.replaceState({},'',url); };
  async function loadList() {
    const params = new URLSearchParams({ ...filters(), limit:String(state.pageSize), offset:String((state.page-1)*state.pageSize) });
    $('literatureStatus').textContent=t('loading'); $('literatureRows').innerHTML='';
    try {
      const response=await fetch(`/api/literature-fusions?${params}`,{cache:'no-store'});
      if(!response.ok) throw new Error(String(response.status));
      const data=await response.json(); state.total=Number(data.total||0);
      renderList(data.fusions||[]); renderPagination(); $('literatureStatus').textContent=data.total ? '' : t('noResults');
    } catch (error) { $('literatureStatus').textContent=t('unavailable'); $('literatureRows').innerHTML=''; renderPagination(); }
  }
  function renderList(rows) {
    if(!rows.length){ $('literatureRows').innerHTML=`<p class="empty">${esc(t('noResults'))}</p>`; return; }
    $('literatureRows').innerHTML=rows.map((row) => `<button class="literature-row ${row.gene_pair_id===state.selected?'selected':''}" type="button" data-id="${esc(row.gene_pair_id)}"><strong>${esc(row.fusion_name || row.gene_pair_id)}</strong><small>${Number(row.article_count||0)} ${esc(t('papers'))} · ${Number(row.evidence_count||0)} ${esc(t('claims'))}</small>${tags(row.cancers)}${tags(row.pathways)}${tags(row.drugs)}</button>`).join('');
    document.querySelectorAll('.literature-row').forEach((button) => button.addEventListener('click', () => loadProfile(button.dataset.id)));
  }
  function renderPagination() {
    const pages=Math.max(1,Math.ceil(state.total/state.pageSize));
    $('literatureResultCount').textContent=`${state.total} ${t('results').toLowerCase()}`;
    $('literaturePage').textContent=`${t('page')} ${state.page} ${t('of')} ${pages}`;
    $('literaturePrev').disabled=state.page<=1; $('literatureNext').disabled=state.page>=pages;
  }
  async function loadProfile(id) {
    state.selected=id; setUrl(id); $('literatureDetail').innerHTML=`<p class="empty">${esc(t('loading'))}</p>`; await loadList();
    try {
      const response=await fetch(`/api/literature-fusions/${encodeURIComponent(id)}`,{cache:'no-store'});
      if(!response.ok) throw new Error(String(response.status)); renderProfile(await response.json());
    } catch (error) { $('literatureDetail').innerHTML=`<p class="empty">${esc(t('unavailable'))}</p>`; }
  }
  function articleLinks(article) { return `${article.doi_url?`<a href="${esc(article.doi_url)}" target="_blank" rel="noopener noreferrer">${t('openDoi')}</a>`:''}${article.pubmed_url?`<a href="${esc(article.pubmed_url)}" target="_blank" rel="noopener noreferrer">${t('openPubmed')}</a>`:''}`; }
  function renderProfile(data) {
    const fusion=data.fusion||{}, summary=data.summary||{}, claims=data.claims||[], articles=data.articles||[];
    $('literatureDetail').innerHTML=`<div class="literature-detail-head"><p class="eyebrow">${esc(t('eyebrow'))}</p><h2>${esc(fusion.fusion_name||fusion.gene_pair_id)}</h2><p class="muted">${esc(t('sourceBound'))}</p></div><div class="literature-summary"><div><span>${esc(t('papers'))}</span><strong>${Number(summary.article_count||0)}</strong></div><div><span>${esc(t('claims'))}</span><strong>${Number(summary.evidence_count||0)}</strong></div></div><section class="literature-block"><h3>${esc(t('cancerContext'))}</h3>${tags(summary.cancers)}</section><section class="literature-block"><h3>${esc(t('pathways'))}</h3>${tags(summary.pathways)}</section><section class="literature-block"><h3>${esc(t('drugs'))}</h3>${tags(summary.drugs)}</section><section class="literature-block"><h3>${esc(t('evidence'))}</h3>${claims.length?claims.map((claim)=>`<article class="literature-claim"><strong>${esc(claim.predicate||t('evidenceType'))}</strong><span>${esc(claim.evidence_type||'')}</span><p>${esc(claim.object_text||claim.evidence_sentence||'')}</p>${claim.evidence_sentence&&claim.object_text?`<blockquote>${esc(claim.evidence_sentence)}</blockquote>`:''}<small>${esc(claim.title||'')} ${articleLinks(claim)}</small></article>`).join(''):`<p class="muted">${esc(t('noEvidence'))}</p>`}</section><section class="literature-block"><h3>${esc(t('sourcePapers'))}</h3>${articles.length?articles.map((article)=>`<article class="literature-paper"><strong>${esc(article.title||article.article_id)}</strong><small>${esc(article.journal||'')} · ${esc(article.publication_date||'')}</small><div>${articleLinks(article)}</div></article>`).join(''):`<p class="muted">${esc(t('noPapers'))}</p>`}</section>`;
  }
  document.addEventListener('DOMContentLoaded', () => {
    document.documentElement.dataset.theme=localStorage.getItem('fusion-theme')||'dark'; setLanguage();
    $('langButton').addEventListener('click',()=>{state.lang=state.lang==='en'?'zh':'en';localStorage.setItem('fusion-language',state.lang);setLanguage();loadList();if(state.selected)loadProfile(state.selected);}); $('themeButton').addEventListener('click',setTheme);
    $('literatureFilters').addEventListener('submit',(event)=>{event.preventDefault();state.page=1;setUrl('');state.selected='';$('literatureDetail').innerHTML=`<p class="empty">${esc(t('select'))}</p>`;loadList();});
    $('literaturePrev').addEventListener('click',()=>{if(state.page>1){state.page--;loadList();}}); $('literatureNext').addEventListener('click',()=>{if(state.page<Math.ceil(state.total/state.pageSize)){state.page++;loadList();}});
    const selected=new URLSearchParams(location.search).get('fusion'); loadList().then(()=>selected&&loadProfile(selected));
  });
})();
