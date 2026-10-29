(()=>{
  const lang=localStorage.getItem('fusion-language')||'en';
  const copy={
    en:{eyebrow:'EVIDENCE-GROUNDED ASSISTANT',title:'Ask the Fusion Atlas',lead:'Query gene pairs, breakpoints, isoforms and normal-background evidence in natural language.',examples:'Example questions',scope:'Evidence boundaries',scopeText:'High-confidence detection is not pathogenicity. Absence from normal references does not prove cancer specificity.',placeholder:'Ask about a fusion, isoform or database method…',send:'Send',disclaimer:'Research use only. The assistant does not provide clinical diagnosis or treatment advice.',welcome:'I can search the current atlas through controlled, read-only tools. Ask about database counts, a fusion such as EML4–ALK, normal evidence, or the interpretation limits.',connecting:'Connecting…',online:'Agent ready',local:'Local query mode',offline:'Backend unavailable',error:'The Agent backend could not answer. Check its deployment and API configuration.',thinking:'Checking atlas evidence…',qs:['How many gene pairs and isoforms are in the database?','What evidence is available for EML4–ALK?','What does normal detection mean?']},
    zh:{eyebrow:'基于证据的智能助手',title:'询问融合图谱',lead:'使用自然语言查询 gene pair、breakpoint、isoform 和正常背景证据。',examples:'示例问题',scope:'证据边界',scopeText:'高置信检出不等于致病性；正常参考中未检出不能证明癌症特异性。',placeholder:'询问融合、异构体或数据库方法…',send:'发送',disclaimer:'仅供科研使用；本助手不提供临床诊断或治疗建议。',welcome:'我通过受控的只读工具查询当前图谱。你可以询问数据库规模、EML4–ALK 等融合、正常背景或结果的解释限制。',connecting:'正在连接…',online:'Agent 已就绪',local:'本地查询模式',offline:'后端未连接',error:'Agent 后端未能回答，请检查部署和 API 配置。',thinking:'正在查询图谱证据…',qs:['数据库中有多少个 gene pair 和 isoform？','EML4–ALK 有哪些数据库证据？','正常长读长检出代表什么？']}
  }[lang];
  const $=id=>document.getElementById(id);
  const apiMeta=document.querySelector('meta[name="fusion-agent-api"]')?.content?.replace(/\/$/,'');
  const api=apiMeta||location.origin;
  const history=[];
  const escape=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  function setCopy(){
    $('agentEyebrow').textContent=copy.eyebrow;$('agentTitle').textContent=copy.title;$('agentLead').textContent=copy.lead;
    $('exampleHeading').textContent=copy.examples;$('scopeHeading').textContent=copy.scope;$('scopeText').textContent=copy.scopeText;
    $('agentInput').placeholder=copy.placeholder;$('sendLabel').textContent=copy.send;$('agentDisclaimer').textContent=copy.disclaimer;
    $('agentExamples').innerHTML=copy.qs.map(q=>`<button type="button">${escape(q)}</button>`).join('');
    $('agentExamples').querySelectorAll('button').forEach((b,i)=>b.onclick=()=>{$('agentInput').value=copy.qs[i];$('agentInput').focus()});
  }
  function addMessage(role,text,citations=[],pending=false){
    const article=document.createElement('article');article.className=`agent-message ${role}${pending?' pending':''}`;
    const badge=role==='user'?(lang==='zh'?'你':'You'):'Atlas Agent';
    const links=citations.length?`<div class="agent-citations">${citations.map(c=>`<a href="${escape(c.url)}">${escape(c.label)} ↗</a>`).join('')}</div>`:'';
    article.innerHTML=`<span>${badge}</span><div>${escape(text).replace(/\n/g,'<br>')}${links}</div>`;
    $('agentMessages').append(article);$('agentMessages').scrollTop=$('agentMessages').scrollHeight;return article;
  }
  async function health(){
    try{const response=await fetch(`${api}/api/health`,{headers:{Accept:'application/json'}});if(!response.ok)throw new Error(response.status);const data=await response.json();$('agentStatusDot').className='online';$('agentStatus').textContent=data.mode==='agent'?copy.online:(data.mode==='deepseek'?'DeepSeek Agent':(data.mode==='local_llm'?(lang==='zh'?'本地 Qwen 模型':'Local Qwen model'):copy.local));$('agentMode').textContent=data.mode==='agent'?'OpenAI + read-only tools':(data.mode==='deepseek'?'DeepSeek + read-only tools':(data.mode==='local_llm'?'Qwen + read-only tools':'read-only tools'));}
    catch(error){$('agentStatusDot').className='offline';$('agentStatus').textContent=copy.offline;$('agentMode').textContent=apiMeta||'/api';}
  }
  async function submit(event){
    event.preventDefault();const input=$('agentInput'),message=input.value.trim();if(!message)return;
    addMessage('user',message);input.value='';input.disabled=true;$('agentSend').disabled=true;const wait=addMessage('assistant',copy.thinking,[],true);
    try{
      const response=await fetch(`${api}/api/chat`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message,language:lang,history:history.slice(-8)})});
      if(!response.ok)throw new Error(response.status);const data=await response.json();wait.remove();addMessage('assistant',data.answer,data.citations||[]);history.push({role:'user',content:message},{role:'assistant',content:data.answer});
    }catch(error){wait.remove();addMessage('assistant',copy.error);console.error(error)}finally{input.disabled=false;$('agentSend').disabled=false;input.focus()}
  }
  setCopy();$('agentStatus').textContent=copy.connecting;addMessage('assistant',copy.welcome);$('agentForm').addEventListener('submit',submit);$('agentInput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('agentForm').requestSubmit()}});health();
})();

