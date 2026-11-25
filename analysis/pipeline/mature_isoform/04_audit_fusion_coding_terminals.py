#!/usr/bin/env python3
"""Audit read-level coding-terminal coverage for selected fusion samples.

This deliberately audits individual supporting reads rather than selecting a
median terminal boundary.  It is intended as the first terminal-aware step
before any full fusion-protein claim.
"""
from __future__ import annotations
import argparse, csv, gzip, re
from collections import defaultdict
from pathlib import Path

CIGAR=re.compile(r"(\d+)([MIDNSHP=X])")
ATTR=re.compile(r'([^;\s]+) "([^"]+)"')

def op(path): return gzip.open(path,"rt",encoding="utf-8",newline="") if str(path).endswith(".gz") else open(path,encoding="utf-8",newline="")
def bp(x):
 c,p,s=x.rsplit(":",2); return c,int(p),s
def blocks(pos,cigar):
 r=pos-1; start=r; out=[]
 for n,o in CIGAR.findall(cigar):
  n=int(n)
  if o in "M=X": r+=n
  elif o=="D": r+=n
  elif o=="N":
   if r>start: out.append((start,r))
   r+=n; start=r
 if r>start: out.append((start,r))
 return out
def boundary(a,position,strand,side):
 if side=="left": return min(abs((e if strand=="+" else s+1)-position) for s,e in a)
 return min(abs((s+1 if strand=="+" else e)-position) for s,e in a)
def covered(a,p): return any(s <= p-1 < e for s,e in a)

def cds_terminals(gtf, genes):
 cds=defaultdict(list)
 with op(gtf) as h:
  for line in h:
   if not line or line[0]=="#": continue
   f=line.rstrip().split("\t")
   if len(f)<9 or f[2]!="CDS": continue
   d=dict(ATTR.findall(f[8])); gene=d.get("gene_name","")
   if gene in genes: cds[(gene,d.get("transcript_id",""),f[0],f[6])].append((int(f[3]),int(f[4])))
 out=defaultdict(list)
 for (g,t,c,s),x in cds.items():
  # coding start and coding stop in transcript orientation, 1-based genomic positions
  start=min(a for a,b in x) if s=="+" else max(b for a,b in x)
  stop=max(b for a,b in x) if s=="+" else min(a for a,b in x)
  out[(g,c,s)].append((t,start,stop))
 return out

def main():
 p=argparse.ArgumentParser(); p.add_argument("--run-dir",type=Path,required=True);p.add_argument("--metadata-root",type=Path,required=True);p.add_argument("--gtf",type=Path,required=True);p.add_argument("--samples",required=True);p.add_argument("--output-dir",type=Path,required=True);a=p.parse_args()
 samples=[x for x in a.samples.split(",") if x]; a.output_dir.mkdir(parents=True,exist_ok=True)
 terms=cds_terminals(a.gtf,{"EML4","ALK"}); rows=[]
 for sample in samples:
  ia=a.run_dir/"checkpoints"/sample/"isoform_audit.tsv.gz"; ra=a.run_dir/"checkpoints"/sample/"read_audit.tsv.gz"; sam=a.run_dir/"checkpoints"/sample/f"{sample}.fusion_reads.hg38.sam"
  if not (ia.exists() and ra.exists() and sam.exists()):
   rows.append({"sample_id":sample,"status":"MISSING_CHECKPOINT"}); continue
  targets={r["nr_isoform_id"]:(r["left_breakpoint"],r["right_breakpoint"]) for r in csv.DictReader(op(ia),delimiter="\t") if r.get("fusion_name")=="EML4--ALK" and r.get("nr_isoform_id")}
  clean={(r["nr_isoform_id"],r["raw_id"]) for r in csv.DictReader(op(ra),delimiter="\t") if r.get("status")=="PASS" and r.get("nr_isoform_id") in targets}
  aln=defaultdict(list)
  with open(sam,encoding="utf-8",errors="replace") as h:
   for l in h:
    if l.startswith("@") or not l.strip(): continue
    f=l.rstrip().split("\t");
    if len(f)>=6 and f[2]!="*": aln[f[0]].append((f[2],int(f[3]),int(f[4]),blocks(int(f[3]),f[5])))
  for nr,(lb,rb) in targets.items():
   lc,lp,ls=bp(lb); rc,rp,rs=bp(rb)
   for n,rid in sorted(clean):
    if n!=nr: continue
    x=aln[rid]; left=[z for z in x if z[0].removeprefix("chr")==lc.removeprefix("chr") and boundary(z[3],lp,ls,"left")<=100]
    right=[z for z in x if z[0].removeprefix("chr")==rc.removeprefix("chr") and boundary(z[3],rp,rs,"right")<=100]
    if not left or not right: continue
    L=min(left,key=lambda z:boundary(z[3],lp,ls,"left")); R=min(right,key=lambda z:boundary(z[3],rp,rs,"right"))
    lt=[t for t,start,stop in terms[("EML4",lc,ls)] if covered(L[3],start)]
    rt=[t for t,start,stop in terms[("ALK",rc,rs)] if covered(R[3],stop)]
    state="DIRECT_FULL_CODING_CANDIDATE" if lt and rt else "FIVE_PRIME_CODING_PARTIAL" if not lt else "THREE_PRIME_CODING_PARTIAL"
    rows.append({"sample_id":sample,"nr_isoform_id":nr,"raw_id":rid,"left_breakpoint":lb,"right_breakpoint":rb,"left_5p_terminal":min(s for s,e in L[3]) +1 if ls=="+" else max(e for s,e in L[3]),"right_3p_terminal":max(e for s,e in R[3]) if rs=="+" else min(s for s,e in R[3])+1,"eml4_cds_start_transcripts":";".join(lt),"alk_cds_stop_transcripts":";".join(rt),"coding_terminal_status":state})
 fields=["sample_id","nr_isoform_id","raw_id","left_breakpoint","right_breakpoint","left_5p_terminal","right_3p_terminal","eml4_cds_start_transcripts","alk_cds_stop_transcripts","coding_terminal_status"]
 with open(a.output_dir/"eml4_alk_read_terminal_audit.tsv","w",newline="",encoding="utf-8") as h:
  w=csv.DictWriter(h,fieldnames=fields,delimiter="\t",extrasaction="ignore");w.writeheader();w.writerows(rows)
 print({"rows":len(rows),"output":str(a.output_dir/"eml4_alk_read_terminal_audit.tsv")})
if __name__=="__main__": main()
