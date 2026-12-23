"""Read-only checks by default. Local core installation requires an explicit mode."""
from pathlib import Path
import os,sys,hashlib,sqlite3,shutil,json,csv,re,tempfile
base=Path(os.getenv('FUSION_INPUT',Path.home()/'Documents/Fusion/domain_test'))/'v1_freeze_20261222'
core=Path('analysis/database/fusion_longread_core.sqlite').resolve()
source=base/'inputs'
def checksum(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):
 db=sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True)
 db.row_factory=sqlite3.Row
 return db
def check(test,msg):
 if not test:raise RuntimeError(msg)
def verify():
 db=read(base/'candidate.sqlite')
 check(db.execute('pragma quick_check').fetchone()[0]=='ok','integrity')
 for path,h in json.loads(db.execute('select manifest from residue_meta').fetchone()[0]).items():check(checksum(source/path)==h,path)
 records=json.loads(Path('docs/data/residues-v1.json').read_text('utf8'))['records']
 refs={g:''.join((source/f).read_text().split('>')[-1].splitlines()[1:]) for g,f in dict(FUS='FUS.fa',RUNX1='runx.tmp',NPM1='NPM1.fa',ALK='site_pilot/ALK.fa',MSI2='MSI.tmp',EZR='EZR.fa').items()}
 form={(x['sample_id'],x['isoform_key']):x for x in csv.DictReader(next(source.glob('14*/*final_orf_characterization.tsv')).open(),delimiter='\t') if x['crosses_junction']=='1' and x['orf_strand']=='+'}
 web={(e['id'],e['experiment']) for o in records.values() if o['reads']>=2 for e in o['items']}
 check(web==set(map(tuple,db.execute('select * from residue_link'))),'web links')
 check(not db.execute('select 1 from residue_hash where expected<>actual').fetchone(),'hash')
 check(not db.execute("select 1 from residue_source where source_grade not in ('A','A-group','A-region','A-domain')").fetchone(),'grade')
 check(not db.execute('select 1 from residue_target where modal_reads<2').fetchone(),'support')
 for t in db.execute('select * from residue_target'):
  k=t['sample'],t['isoform_key'];x=form[k];o=records[k[1]+'-'+k[0]]
  p=o['pep'];a=refs[t['parent']];pad=10 if t['first']==t['last'] else 0
  w=a[t['first']-1-pad:t['last']+pad]
  check(any(hashlib.sha256((p+stop).encode()).hexdigest()==x['protein_sha256'] for stop in ('','*')),k)
  check(len(w)==2*pad+t['last']-t['first']+1 and a.find(w)==a.rfind(w) and p.find(w)==p.rfind(w)==t['aa_start']-1-pad and w in p,k)
  b=int(x['orf_start_nt']);j=int(x['junction_offset_nt'])
  check(t['nt_start']==b+3*(t['aa_start']-1) and t['nt_end']==b+3*t['aa_end']-1,k)
  check((t['nt_end']+3*pad<=j if x['fusion'].startswith(t['parent']+'--') else t['nt_start']-3*pad>j and x['fusion'].endswith('--'+t['parent'])),k)
  check(int(x['modal_reads'])==t['modal_reads']==o['reads'] and x['fusion']==t['event'],k)
 check(db.execute('select count(*) from residue_search').fetchone()[0]==len(web),'index')
 print('PASS',len(web),'links',len(records),'sample ORFs')
 db.close()
def switch(mode):
 check(mode in ('install-local','rollback-local'),'unknown action')
 candidate=base/'candidate.sqlite';backup=base/'pre-switch.sqlite'
 expected=base/'core.sqlite' if mode=='install-local' else candidate
 check(not any(Path(str(core)+s).exists() for s in ['-wal','-shm','-journal']),'offline switch only')
 before=checksum(core)
 if mode=='install-local':
  # SQLite backup changes header counters. Compare all other bytes before replacing.
  with core.open('rb') as f,expected.open('rb') as g:
   a,b=f.read(100),g.read(100)
   check(a[:24]+a[28:92]+a[96:]==b[:24]+b[28:92]+b[96:],'header changed')
   while chunk:=f.read(1<<20):check(chunk==g.read(len(chunk)),'core changed')
   check(not g.read(1),'core changed')
  if not backup.exists():shutil.copy2(core,backup)
  check(checksum(backup)==before,'backup mismatch')
  target=candidate
 else:
  check(checksum(candidate)==before,'live changes; rollback refused')
  target=backup
 fd,name=tempfile.mkstemp(dir=core.parent);os.close(fd)
 try:
  shutil.copy2(target,name)
  check(checksum(Path(name))==checksum(target) and checksum(core)==before,'state changed')
  os.replace(name,core)
 finally:Path(name).unlink(missing_ok=True)
if __name__=='__main__':
 verify()
 if len(sys.argv)>1:switch(sys.argv[1])
