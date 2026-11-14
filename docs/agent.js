(()=>{
  const lang=localStorage.getItem('fusion-language')||'en';
  const copy={
    en:{
      eyebrow:'EVIDENCE-GROUNDED ASSISTANT',title:'Ask the Fusion Atlas',
      lead:'Query gene pairs, breakpoints, isoforms and normal-background evidence in natural language.',
      examples:'Example questions',scope:'Evidence boundaries',
      scopeText:'High-confidence detection is not pathogenicity. Absence from normal references does not prove cancer specificity.',
      placeholder:'Ask about a fusion, isoform or database method…',send:'Send',
      disclaimer:'Research use only. The assistant does not provide clinical diagnosis or treatment advice.',
      welcome:'Query and analyze PC-FRIA data, or search for more information about fusion events.',
      connecting:'Connecting…',online:'Atlas assistant connected',local:'Local query mode',offline:'Atlas assistant disconnected',
      error:'The Agent could not complete this request safely. Check the service status and retry.',
      clear:'Clear',download:'Download',you:'You',agent:'Atlas Agent',
      provider:'Answer model',providerHint:'Skills and evidence sources remain the same.',ollama:'Local Ollama',deepseek:'DeepSeek API',
      request:'Request',skill:'Skill',release:'Data release',route:'Route',query:'Query',rows:'Rows',truncated:'truncated',empty:'No database rows returned',
      stages:['Selecting a reviewed Skill','Loading the selected Skill','Querying the read-only API','Composing an evidence-grounded answer'],
      qs:['How many gene pairs and isoforms are in the database?','What evidence is available for EML4–ALK?','What does reconstructed FFPM mean?']
    },
    zh:{
      eyebrow:'基于证据的智能助手',title:'询问融合图谱',
      lead:'使用自然语言查询 gene pair、breakpoint、isoform 和正常背景证据。',
      examples:'示例问题',scope:'证据边界',
      scopeText:'高置信检出不等于致病性；正常参考中未检出不能证明癌症特异性。',
      placeholder:'询问融合、异构体或数据库方法…',send:'发送',
      disclaimer:'仅供科研使用；本助手不提供临床诊断或治疗建议。',
      welcome:'可以进行查询和分析PC-FRIA数据，或搜索更多融合事件相关信息。',
      connecting:'正在连接…',online:'图谱助手已连接',local:'本地查询模式',offline:'图谱助手未连接',
      error:'Agent 未能安全完成本次请求，请检查服务状态后重试。',
      clear:'清空',download:'下载',you:'你',agent:'图谱助手',
      provider:'回答模型',providerHint:'切换模型不会改变 Skill 和证据来源。',ollama:'本地 Ollama',deepseek:'DeepSeek API',
      request:'请求编号',skill:'查询流程',release:'数据版本',route:'执行方式',query:'查询编号',rows:'结果行数',truncated:'已截断',empty:'数据库未返回记录',
      stages:['正在选择已审核的 Skill','正在加载选中的 Skill','正在查询只读 API','正在生成基于证据的回答'],
      qs:['数据库中有多少个 gene pair 和 isoform？','EML4–ALK 有哪些数据库证据？','重建 FFPM 代表什么？']
    }
  }[lang];
  const $=id=>document.getElementById(id);
  const apiMeta=document.querySelector('meta[name="fusion-agent-api"]')?.content?.replace(/\/$/,'');
  const api=apiMeta||location.origin;
  const history=[];
  const transcript=[];
  let busy=false;
  let progressTimers=[];
  let progressMessage=null;

  function safeHref(value){
    const href=String(value||'').trim();
    if(!href)return '#';
    if(!/^[a-z][a-z0-9+.-]*:/i.test(href))return href.startsWith('/')||href.startsWith('fusion.html?')?href:'#';
    try{
      const url=new URL(href);
      const allowed=url.protocol==='https:'&&(
        url.hostname==='doi.org'||url.hostname==='www.doi.org'||url.hostname==='pubmed.ncbi.nlm.nih.gov'
      );
      return allowed?href:'#';
    }catch(_){return '#'}
  }

  function appendInlineMarkdown(parent,value){
    const text=String(value||'').replace(/\\([*_-])/g,'$1');
    const leadingLabel=text.match(/^([^：:]{1,28}[：:])\s*(.+)$/);
    if(leadingLabel&&/^(结论|总体判断|文献主要发现|图谱观察|Atlas\s*观察|局限|证据构成|如何解读|Conclusion|Summary|Limitations)[：:]$/i.test(leadingLabel[1])){
      const strong=document.createElement('strong');strong.textContent=leadingLabel[1];parent.append(strong,document.createTextNode(` ${leadingLabel[2]}`));return;
    }
    const pattern=/\*\*(.+?)\*\*/g;
    let cursor=0;let match;
    while((match=pattern.exec(text))!==null){
      if(match.index>cursor)parent.append(document.createTextNode(text.slice(cursor,match.index)));
      const strong=document.createElement('strong');strong.textContent=match[1];parent.append(strong);
      cursor=pattern.lastIndex;
    }
    if(cursor<text.length)parent.append(document.createTextNode(text.slice(cursor)));
  }

  function renderSafeMarkdown(value){
    const root=document.createElement('div');root.className='agent-message-text';
    const rawLines=String(value??'').replace(/\r\n?/g,'\n').split('\n');
    const isPipeLine=line=>/^\s*\\?\|/.test(String(line||''));
    const lines=rawLines.filter((line,index,all)=>{
      if(line.trim())return true;
      let previous=index-1;while(previous>=0&&!all[previous].trim())previous-=1;
      let next=index+1;while(next<all.length&&!all[next].trim())next+=1;
      return !(previous>=0&&next<all.length&&isPipeLine(all[previous])&&isPipeLine(all[next]));
    }).map(line=>line.replace(/\\\|/g,'|').replace(/^\s*\\---+\s*$/,'---'));
    let list=null;
    const closeList=()=>{list=null};
    const tableCells=line=>line.trim().replace(/^\||\|$/g,'').split('|').map(cell=>cell.trim());
    const tableDivider=line=>/^\s*\|?(?:\s*:?-{3,}:?\s*\|)+(?:\s*:?-{3,}:?\s*)\|?\s*$/.test(line);
    for(let index=0;index<lines.length;index+=1){
      const raw=lines[index];
      const line=raw.trimEnd();
      if(!line.trim()){closeList();continue}
      if(/^\s*---+\s*$/.test(line)){
        closeList();const divider=document.createElement('hr');divider.className='agent-section-divider';root.append(divider);continue;
      }
      if(isPipeLine(line)&&index+1<lines.length&&tableDivider(lines[index+1])){
        closeList();const wrap=document.createElement('div');wrap.className='agent-table-wrap';
        const table=document.createElement('table');const thead=document.createElement('thead');const headRow=document.createElement('tr');
        tableCells(line).forEach(value=>{const th=document.createElement('th');appendInlineMarkdown(th,value);headRow.append(th)});
        thead.append(headRow);table.append(thead);const tbody=document.createElement('tbody');index+=2;
        while(index<lines.length&&isPipeLine(lines[index])){
          if(!tableDivider(lines[index])){const row=document.createElement('tr');tableCells(lines[index]).forEach(value=>{const td=document.createElement('td');appendInlineMarkdown(td,value);row.append(td)});tbody.append(row)}
          index+=1;
        }
        index-=1;table.append(tbody);wrap.append(table);root.append(wrap);continue;
      }
      const bullet=line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.+)$/);
      if(bullet){
        if(!list){list=document.createElement('ul');root.append(list)}
        const item=document.createElement('li');appendInlineMarkdown(item,bullet[1]);list.append(item);continue;
      }
      closeList();
      const heading=line.match(/^\s*#{1,4}\s+(.+)$/);
      const plainHeading=!heading&&/^(?:文献主要发现|图谱观察(?:（[^）]*）)?|Atlas\s*观察(?:（[^）]*）)?|证据类型计数(?:（[^）]*）)?|局限|总体判断|如何解读|Conclusion|Summary|Limitations)[：:]?$/i.test(line.trim());
      const node=document.createElement(heading||plainHeading?'strong':'p');
      if(heading||plainHeading)node.className='agent-markdown-heading';
      appendInlineMarkdown(node,heading?heading[1]:line.trim());root.append(node);
    }
    return root;
  }

  function setCopy(){
    $('agentEyebrow').textContent=copy.eyebrow;$('agentTitle').textContent=copy.title;$('agentLead').textContent=copy.lead;
    $('exampleHeading').textContent=copy.examples;$('scopeHeading').textContent=copy.scope;$('scopeText').textContent=copy.scopeText;
    $('agentInput').placeholder=copy.placeholder;$('sendLabel').textContent=copy.send;$('agentDisclaimer').textContent=copy.disclaimer;
    $('agentClear').textContent=copy.clear;$('agentDownload').textContent=copy.download;
    $('providerLabel').textContent=copy.provider;$('providerHint').textContent=copy.providerHint;
    $('agentExamples').replaceChildren(...copy.qs.map(question=>{
      const button=document.createElement('button');button.type='button';button.textContent=question;
      button.addEventListener('click',()=>{$('agentInput').value=question;$('agentInput').focus()});return button;
    }));
  }

  async function loadProviders(){
    const select=$('agentProvider');
    try{
      const response=await fetch(`${api}/api/model-providers`,{headers:{Accept:'application/json'}});
      if(!response.ok)throw new Error(response.status);
      const data=await response.json();const available=Array.isArray(data.available)?data.available:['ollama'];
      select.replaceChildren(...available.map(provider=>{
        const option=document.createElement('option');option.value=provider;option.textContent=copy[provider]||provider;return option;
      }));
      select.value=available.includes(data.default)?data.default:available[0];
    }catch(error){select.value='ollama'}
  }

  function metadataRows(metadata={}){
    const rows=[];
    const friendly={
      'hermes-runtime':lang==='zh'?'多来源研究流程':'Multi-source research workflow',
      'iterative-research-agent':lang==='zh'?'多步证据综合':'Iterative evidence synthesis',
      'deterministic-research-planner':lang==='zh'?'受控研究规划':'Controlled research planning'
    };
    if(metadata.skill)rows.push([copy.skill,friendly[metadata.skill]||metadata.skill]);
    if(metadata.request_id)rows.push([copy.request,metadata.request_id]);
    if(metadata.route_source)rows.push([copy.route,friendly[metadata.route_source]||metadata.route_source]);
    if(metadata.evidence?.query_id)rows.push([copy.query,metadata.evidence.query_id]);
    if(Number.isInteger(metadata.evidence?.row_count)){
      const suffix=metadata.evidence.truncated?` · ${copy.truncated}`:'';
      rows.push([copy.rows,`${metadata.evidence.row_count}${suffix}`]);
    }
    const release=metadata.evidence?.data_release;
    if(release){
      const label=[release.run_id,release.schema_version?`schema ${release.schema_version}`:''].filter(Boolean).join(' · ');
      if(label)rows.push([copy.release,label]);
    }
    if(metadata.evidence?.empty_result)rows.push(['',copy.empty]);
    return rows;
  }

  function addMessage(role,text,citations=[],metadata={}){
    const article=document.createElement('article');article.className=`agent-message ${role}`;
    const badge=document.createElement('span');badge.textContent=role==='user'?copy.you:copy.agent;
    const body=document.createElement('div');
    body.append(renderSafeMarkdown(text));
    const rows=metadataRows(metadata);
    if(rows.length){
      const details=document.createElement('div');details.className='agent-evidence-meta';
      rows.forEach(([label,value])=>{const chip=document.createElement('span');chip.textContent=label?`${label}: ${value}`:value;details.append(chip)});
      body.append(details);
    }
    if(citations.length){
      const links=document.createElement('div');links.className='agent-citations';
      citations.forEach(citation=>{const link=document.createElement('a');link.href=safeHref(citation.url);link.textContent=`${citation.label} ↗`;links.append(link)});
      body.append(links);
    }
    article.append(badge,body);$('agentMessages').append(article);$('agentMessages').scrollTop=$('agentMessages').scrollHeight;
    return article;
  }

  function setProgress(index){
    if(!progressMessage)return;
    progressMessage.querySelector('.agent-progress-stage').textContent=copy.stages[index];
    $('agentMessages').scrollTop=$('agentMessages').scrollHeight;
  }
  function startProgress(){
    stopProgress();
    const article=document.createElement('article');article.className='agent-message assistant agent-thinking';article.setAttribute('role','status');article.setAttribute('aria-live','polite');
    const badge=document.createElement('span');badge.textContent=copy.agent;
    const body=document.createElement('div');
    const progress=document.createElement('div');progress.className='agent-inline-progress';
    const dot=document.createElement('span');dot.className='agent-progress-dot';dot.setAttribute('aria-hidden','true');
    const stage=document.createElement('strong');stage.className='agent-progress-stage';
    progress.append(dot,stage);body.append(progress);article.append(badge,body);
    $('agentMessages').append(article);progressMessage=article;setProgress(0);
    [1400,3200,6000].forEach((delay,index)=>progressTimers.push(setTimeout(()=>setProgress(index+1),delay)));
  }
  function stopProgress(){progressTimers.forEach(clearTimeout);progressTimers=[];if(progressMessage){progressMessage.remove();progressMessage=null}}
  function updateDownload(){$('agentDownload').disabled=!transcript.length}

  function clearConversation(showWelcome=true){
    if(busy)return;
    history.length=0;transcript.length=0;$('agentMessages').replaceChildren();updateDownload();
    if(showWelcome)addMessage('assistant',copy.welcome);
  }

  function downloadConversation(){
    if(!transcript.length)return;
    const payload={exported_at:new Date().toISOString(),language:lang,entries:transcript};
    const blob=new Blob([JSON.stringify(payload,null,2)],{type:'application/json'});
    const url=URL.createObjectURL(blob);const link=document.createElement('a');
    link.href=url;link.download=`fusion-agent-${new Date().toISOString().replace(/[:.]/g,'-')}.json`;link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }

  async function health(){
    try{
      const response=await fetch(`${api}/api/health`,{headers:{Accept:'application/json'}});if(!response.ok)throw new Error(response.status);
      await response.json();$('agentStatusDot').className='online';
      $('agentStatus').textContent=copy.online;$('agentMode').textContent='';$('agentMode').hidden=true;
    }catch(error){$('agentStatusDot').className='offline';$('agentStatus').textContent=copy.offline;$('agentMode').textContent='';$('agentMode').hidden=true}
  }

  async function submit(event){
    event.preventDefault();const input=$('agentInput'),message=input.value.trim();if(!message||busy)return;
    busy=true;addMessage('user',message);transcript.push({role:'user',content:message,created_at:new Date().toISOString()});
    input.value='';input.disabled=true;$('agentSend').disabled=true;startProgress();
    try{
      const response=await fetch(`${api}/api/chat`,{
        method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json'},
        body:JSON.stringify({message,language:lang,history:history.slice(-8),model_provider:$('agentProvider').value})
      });
      let data={};try{data=await response.json()}catch(parseError){/* generic error below */}
      if(!response.ok)throw new Error(data?.detail||data?.error?.message||`HTTP ${response.status}`);
      stopProgress();
      addMessage('assistant',data.answer,data.citations||[],data);
      history.push({role:'user',content:message},{role:'assistant',content:data.answer});
      transcript.push({
        role:'assistant',content:data.answer,citations:data.citations||[],request_id:data.request_id||null,
        skill:data.skill||null,route_source:data.route_source||null,evidence:data.evidence||{},created_at:new Date().toISOString()
      });
    }catch(error){
      stopProgress();
      addMessage('assistant',copy.error);transcript.push({role:'error',content:copy.error,created_at:new Date().toISOString()});console.error(error);health();
    }finally{
      stopProgress();busy=false;input.disabled=false;$('agentSend').disabled=false;input.focus();updateDownload();
    }
  }

  setCopy();$('agentStatus').textContent=copy.connecting;clearConversation(true);
  $('agentForm').addEventListener('submit',submit);
  $('agentClear').addEventListener('click',()=>clearConversation(true));
  $('agentDownload').addEventListener('click',downloadConversation);
  $('agentInput').addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();$('agentForm').requestSubmit()}});
  loadProviders();health();setInterval(health,30000);
})();

