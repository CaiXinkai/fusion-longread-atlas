"""Run at repository root. Build a candidate without writing to the live core."""
import csv, hashlib, json, re, sqlite3, shutil, os, collections
from pathlib import Path
root=Path(os.getenv('FUSION_INPUT',Path.home()/'Documents/Fusion/domain_test'))
freeze=root/'v1_freeze_20261222'
src=freeze/'inputs'
web=Path('docs')
def digest(x):return hashlib.sha256(x).hexdigest()
def enc(x):return json.dumps(x,ensure_ascii=False,sort_keys=True)
if not src.exists():
 tmp=freeze/'snapshot.tmp'
 for f in [*root.glob('14*/*final_orf_characterization.tsv'),*root.glob('*pep'),*root.glob('*.fa'),*root.glob('*.tmp'),root/'MYC.tsv',root/'transfer.tsv',root/'genes328',*root.glob('human328/*.tsv'),*root.glob('review916/*.tsv'),*root.glob('saturation/*.tsv'),*Path('site_pilot').glob('*.fa'),Path('site_pilot/mapping.tsv')]:
  if not f.is_file():continue
  dst=tmp/(f.relative_to(root) if f.is_absolute() else f)
  dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(f,dst)
 tmp.rename(src)
manifest={str(f.relative_to(src)):digest(f.read_bytes()) for f in src.rglob('*') if f.is_file()}
mf=freeze/'manifest.json'
if mf.exists():assert json.loads(mf.read_text('utf8'))==manifest
else:mf.write_text(enc(manifest),'utf8')
def rows(n):return list(csv.DictReader((src/n).open(encoding='utf-8-sig'),delimiter='\t'))
def ref(n):return ''.join((src/n).read_text().split('>')[-1].splitlines()[1:])
refs={'FUS':ref('FUS.fa'),'NPM1':ref('NPM1.fa'),'RUNX1':ref('runx.tmp'),'ALK':ref('site_pilot/ALK.fa'),'MSI2':ref('MSI.tmp'),'EZR':ref('EZR.fa'),'MYC':ref('MYC.fa')[15:]}
P={r.split('.p')[0]:''.join(r.splitlines()[1:]) for r in next(src.glob('*pep')).read_text().split('>')[1:]}
D={};checks=[]
for x in rows(next(src.glob('14*/*final_orf_characterization.tsv')).relative_to(src)):
 k=x['transcript_id'];p=P[k];h=digest(p.encode());checks.append((k,x['protein_sha256'],h))
 assert h==x['protein_sha256'] and len(p)==int(x['protein_aa']),k
 if x['crosses_junction']=='1' and x['orf_strand']=='+':
  key=x['sample_id'],x['isoform_key'];assert key not in D
  D[key]=x,p.rstrip('*')
rep={}
for fn in (web/'data/representative-rna').glob('*.json'):
 for pair,options in json.loads(fn.read_text('utf8')).items():
  for o in options:
   if o.get('pep'):rep[pair,o['sample'],o['nr'],o['pep'],o['start']]=o['sha']
events={};sites={};links=set();review=[];audit=[];display={}
def evidence(kind,source,construct,pos,func,condition,grade,url,quote=''):
 v=[url,construct,pos,func,condition,source]
 uid=digest(enc(v).encode());events[uid]=(kind,*v,grade,quote);return uid
def hold(status,row):review.append((status,enc(row)))
def project(key,g,n,end,ids,grade='B-window',expected=None,variant=''):
 x,p=D[key];sample,iso=key;f=x['fusion'];a=refs[g];j=int(x['junction_offset_nt']);b=int(x['orf_start_nt']);reads=int(x['modal_reads'])
 pad=10 if n==end else 0;w=a[max(0,n-pad-1):end+pad];i=p.find(w)+1+pad;u=b+(i-1)*3;v=u+3*(end-n)+2
 count=lambda s:sum(1 for _ in re.finditer('(?='+re.escape(w)+')',s))
 c,t=count(a),count(p)
 state=('terminal' if len(w)!=end-n+1+2*pad else 'repeated' if c>1 or t>1 else 'unmatched' if not t else 'junction' if not (v+pad*3<=j if f.startswith(g+'--') else u-pad*3>j and f.endswith('--'+g)) else 'conflict' if expected and (expected[0]!=i or expected[1]!=u) else 'U' if not ids else 'ok')
 audit.append((sample,iso,g,n,end,c,t,state,reads,int(reads<2)))
 if state!='ok':hold(state,[key,g,n,end,ids]);return
 sid=digest(enc([sample,iso,g,n,end]).encode())
 aa=a[n-1]+str(n) if n==end else f'{n}–{end}'
 sites[sid]=(sample,iso,g,n,end,f,i,i+end-n,u,v,reads,grade,aa,variant)
 for eid in ids:links.add((sid,eid))
 pair=f.replace('--','|');nr=x['transcript_id'].split('|')[1].split('=')[1]
 sha=rep.get((pair,sample,nr,p,b))
 display[sid]=(sha,p,j,b)
H='human328/';F='review916/'
ids={}
for r in rows(H+'evidence.tsv'):
 name=r['id'];group=name in ['E02','E03']
 ids[name]=evidence('group' if group else 'protein',r['source'],r['experiment'],r['parent_sites'],r['function'],r['location'],'A-group' if group else r['grade'],r['url'],r['excerpt'])
for r in rows(H+'mapping.tsv'):
 n=int(r['site'][1:]);project((r['sample'],r['key']),r['parent'],n,n,[ids[i] for i in r['evidence'].split(',') if i!='E06'],expected=(int(r['target_aa'][1:]),int(r['transcript_start'])))
for r in rows(H+'same_fusion.tsv'):
 k=next(k for k in D if k[1]==r['key']);n=int(r['Q01196'][1:])
 project(k,'RUNX1',n,n,[evidence('protein',r['fusion'],r['paper_variant'],r['Q01196'],r['result'],'同融合实验','A',r['url'],r['excerpt'])],expected=(int(r['ORF'][1:]),int(r['nt'])))
for r in rows(F+'experiments.tsv'):
 ids[r['ID']]=evidence('group',r['source'],r['group'],r['changes'],r['result'],r['location'],'A-group',r['article'])
fm={(r['sample'],r['key'],int(r['FUS_P35637'][1:])):r for r in rows(F+'FUS_mapping.tsv')}
for r in rows(F+'FUS_audit.tsv'):
 k=r['sample'],r['key'];n=int(r['parent_pos']);z=fm.get((*k,n))
 project(k,'FUS',n,n,[ids[t] for t in z['experiments'].split(',')] if z and z['grade']!='U' else [],expected=(int(z['ORF'][1:]),int(z['nt_start'])) if z else None)
for r in rows(F+'MSI2_domain.tsv')+rows(F+'EZR_region.tsv'):
 m=r['source'].startswith('MSI2');g='MSI2' if m else 'EZR';n,end=(24,91) if m else (1,88)
 e=evidence('region',r['source'],'ΔRRM1' if m else 'FERM DL','RRM1' if m else '1–88','删除 RRM1 后集落形成减少，映射仅覆盖 Pfam 匹配区' if m else 'FERM 区域删除影响激酶激活','Fig 2B','A-domain' if m else 'A-region','https://pmc.ncbi.nlm.nih.gov/articles/PMC12779265/' if m else r['article'],r.get('excerpt',''))
 project((r['sample'],r['key']),g,n,end,[e],'B-domain' if m else 'B-region')
for r in rows('site_pilot/mapping.tsv'):
 g,m=r['annotation'].split();k=r['sample'],r['isoform_key']
 if k not in D or g!='ALK' or not r['evidence'].startswith('EML4-ALK') or not r['aa_pos']:hold('pilot_pending',r);continue
 n=int(re.search('[0-9]+',m)[0]);assert refs[g][n-1]==m[0]
 group='复合' in r['evidence']
 eid=evidence('group' if group else 'protein','EML4--ALK','C1156Y + L1198F' if group else m,'C1156 L1198' if group else m,r['evidence'],'来源融合','A-group' if group else 'A',r['url'])
 project(k,g,n,n,[eid],expected=(int(r['aa_pos']),int(r['transcript_nt_start'])),variant=r['variant'])
for filename in ['MYC.tsv','transfer.tsv']:
 for r in rows(filename):hold('parent_or_viral',r)
hold('RNA_pending',{'event':'PVT1--MYC','url':'https://pmc.ncbi.nlm.nih.gov/articles/PMC13402033/'})
print(len(checks),len(sites),collections.Counter(row[5] for s,row in sites.items() if not display[s][0]),collections.Counter(x[0] for x in review))
# Publication tables are distinct from unverified inputs and coverage logs.
for eid,e in events.items():
 if e[7]=='A-report':hold('unshown',e)
db=freeze/'stage.sqlite'
if db.exists():raise RuntimeError('Existing stage needs inspection')
dbcopy=sqlite3.connect('file:'+ (freeze/'core.sqlite').as_posix()+'?mode=ro',uri=True)
con=sqlite3.connect(db);dbcopy.backup(con);dbcopy.close()
con.executescript("""
PRAGMA foreign_keys=ON;
CREATE TABLE residue_meta(version PRIMARY KEY,scope,manifest);
CREATE TABLE residue_hash(transcript PRIMARY KEY,expected,actual,CHECK(expected=actual));
CREATE TABLE residue_audit(sample,isoform_key,parent,first,last,parent_hits,target_hits,status,reads,low_support);
CREATE TABLE residue_review(status,payload);
CREATE TABLE residue_source(id PRIMARY KEY,kind,url,construct,site_set,activity,conditions,source_event,source_grade,excerpt);
CREATE TABLE residue_target(id PRIMARY KEY,sample,isoform_key,parent,first,last,event,aa_start,aa_end,nt_start,nt_end,modal_reads,target_grade,parent_label,variant,UNIQUE(sample,isoform_key,parent,first,last),CHECK(modal_reads>=2));
CREATE TABLE residue_link(target REFERENCES residue_target,source REFERENCES residue_source,PRIMARY KEY(target,source));
CREATE TABLE residue_rna(id PRIMARY KEY,event,nt_start,nt_end,source_grade,target_grade);
CREATE VIRTUAL TABLE residue_search USING fts5(target,source,event,terms,tokenize='trigram');
""")
scope='916篇基础筛查，63篇优先，另300篇抽样。未覆盖到优先或抽样文献的亲本仅完成基础检索与规则筛查。目标仅表示参考序列保留，不代表样本突变、耐药或实测表型。'
con.execute('insert into residue_meta values(?,?,?)',('v1_freeze_20261222',scope,enc(manifest)))
def insert(t,r):con.execute('insert into residue_'+t+' values('+','.join('?'*len(r))+')',r)
for row in checks:insert('hash',row)
for row in audit:insert('audit',row)
for row in review:insert('review',row)
data={}
for sid,row in sites.items():
 sample,iso,g,n,end,f,i,l,u,v,reads,grade,aa,var=row
 sha,p,j,b=display[sid];low=reads<2
 if low:insert('review',('low_support',enc([row,[events[e] for s,e in links if s==sid]])))
 else:insert('target',(sid,*row))
 key=iso+'-'+sample
 rec=data.setdefault(key,dict(pair=f.replace('--','|'),sample=sample,iso=iso,reads=reads,sha=sha,pep=p,start=b,j=j,variant=var,items=[]))
 for s,e in sorted(links):
  if s!=sid:continue
  kind,url,construct,pos,func,cond,source,sg,quote=events[e]
  if not low:
   con.execute('insert or ignore into residue_source values(?,?,?,?,?,?,?,?,?,?)',(e,*events[e]))
   insert('link',(sid,e));insert('search',(sid,e,f,' '.join([sample,g,aa,p[i-1]+str(i),construct,source,func,var])))
  rec['items'].append(dict(id=sid,experiment=e,source=source,sg=sg,tg=grade,construct=construct,func=func,condition=cond,url=url,quote=quote,aa=g+' '+aa,i=i,l=l,nt=u,end=v,kind=kind))
for kind in ['protein','region','group']:
 con.execute(f"""CREATE TABLE residue_{kind} AS SELECT l.target,l.source,s.source_grade,t.target_grade FROM residue_link l JOIN residue_source s ON s.id=l.source JOIN residue_target t ON t.id=l.target WHERE kind=?""",(kind,))
con.commit();con.close()
ro=sqlite3.connect('file:'+db.as_posix()+'?mode=ro',uri=True)
assert ro.execute('pragma quick_check').fetchone()==('ok',)
assert not ro.execute('pragma foreign_key_check(residue_link)').fetchall()
assert not ro.execute("select * from residue_audit where status='ok' and (target_hits!=1 or parent_hits!=1)").fetchone()
report={t:ro.execute('select count(*) from residue_'+t).fetchone()[0] for t in ['hash','target','source','link','protein','region','group','rna','review','search']}
assert report['link']==report['search']==sum(report[t] for t in ['protein','region','group'])
ro.close()
for obj in data.values():
 assert all(1<=r['i']<=r['l']<=len(obj['pep']) for r in obj['items'])
obj=enc(dict(scope=scope,records=data))
(freeze/'preflight.json').write_text(enc(report),'utf8')
os.replace(db,freeze/'candidate.sqlite')
dst=web/'data/residues-v1.json';stage=dst.with_suffix('.tmp')
stage.write_text(obj,'utf8');os.replace(stage,dst)
print(report)
