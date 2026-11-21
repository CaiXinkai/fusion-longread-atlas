#!/usr/bin/env python3
"""Build long-read-constrained, reference-completed fusion hypotheses.

This is deliberately *not* a Cartesian product of all transcripts matching a
fusion breakpoint.  An input entity remains one long-read-supported isoform.
Only protein-coding transcript models whose complete exon chain is compatible
with every observed block on that side are used to complete unobserved terminal
sequence.  Observed and imputed nucleotides are counted separately.

The output has one row per result-equivalence class, not one row per transcript
pair.  It must be presented as a reference-completed hypothesis, never as a
new observed isoform or proof of protein expression.
"""
from __future__ import annotations

import argparse, csv, gzip, hashlib, json, re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ATTR = re.compile(r'(\S+)\s+"([^"]+)"')
COMP = str.maketrans("ACGTNacgtn", "TGCANtgcan")
CODONS = {"TTT":"F","TTC":"F","TTA":"L","TTG":"L","TCT":"S","TCC":"S","TCA":"S","TCG":"S","TAT":"Y","TAC":"Y","TAA":"*","TAG":"*","TGT":"C","TGC":"C","TGA":"*","TGG":"W","CTT":"L","CTC":"L","CTA":"L","CTG":"L","CCT":"P","CCC":"P","CCA":"P","CCG":"P","CAT":"H","CAC":"H","CAA":"Q","CAG":"Q","CGT":"R","CGC":"R","CGA":"R","CGG":"R","ATT":"I","ATC":"I","ATA":"I","ATG":"M","ACT":"T","ACC":"T","ACA":"T","ACG":"T","AAT":"N","AAC":"N","AAA":"K","AAG":"K","AGT":"S","AGC":"S","AGA":"R","AGG":"R","GTT":"V","GTC":"V","GTG":"V","GCT":"A","GCC":"A","GCA":"A","GCG":"A","GAT":"D","GAC":"D","GAA":"E","GAG":"E","GGT":"G","GGC":"G","GGA":"G","GGG":"G"}

def clean(x): return "" if x is None else str(x).strip()
def revcomp(x): return x.translate(COMP)[::-1]
def open_text(p): return gzip.open(p,"rt",encoding="utf-8",newline="") if p.suffix==".gz" else p.open("r",encoding="utf-8",newline="")
def attrs(x): return dict(ATTR.findall(x))
def strip_version(x): return clean(x).split(".",1)[0]
def translate(x): return "".join(CODONS.get(x[i:i+3],"X") for i in range(0,len(x)-2,3)).rstrip("*")

class Fasta:
    def __init__(self,path):
        fai=Path(str(path)+".fai")
        if not fai.is_file(): raise FileNotFoundError(f"Missing FASTA index: {fai}; run samtools faidx")
        self.h=path.open("rb"); self.idx={}
        for line in fai.read_text().splitlines():
            n,l,o,b,w=line.split("\t")[:5]; rec=(int(l),int(o),int(b),int(w)); self.idx[n]=rec; self.idx.setdefault(n.removeprefix("chr"),rec)
    def fetch(self,chrom,start,end):
        rec=self.idx.get(chrom) or self.idx.get(chrom.removeprefix("chr"))
        if not rec or start<1 or end<start or end>rec[0]: raise ValueError(f"Invalid reference interval {chrom}:{start}-{end}")
        _,off,bases,width=rec; zero=start-1; at=off+(zero//bases)*width+zero%bases; need=end-start+1
        self.h.seek(at); return re.sub(rb"\s+",b"",self.h.read(need+(need//bases+2)*(width-bases)))[:need].decode().upper()
    def close(self): self.h.close()

@dataclass
class Tx:
    tid:str; gene:str; chrom:str; strand:str; biotype:str
    exons:list=field(default_factory=list); cds:list=field(default_factory=list); tags:set=field(default_factory=set)
    def order(self): self.exons.sort(reverse=self.strand=="-"); self.cds.sort(reverse=self.strand=="-")
    def priority(self):
        tags={x.lower() for x in self.tags}
        return 3 if any("mane_select" in x for x in tags) else 2 if any("ensembl_canonical" in x for x in tags) else 1 if "basic" in tags else 0
    def cds_offset(self,pos):
        n=0
        for a,b in self.cds:
            if a<=pos<=b: return n+(pos-a if self.strand=="+" else b-pos)
            n+=b-a+1
        return None
    def extract(self,ref,segments):
        out=[]
        for a,b in segments:
            x=ref.fetch(self.chrom,a,b); out.append(x if self.strand=="+" else revcomp(x))
        return "".join(out)
    def prefix_before(self, pos):
        out=[]
        for a,b in self.exons:
            if a<=pos<=b:
                out.append((a,pos) if self.strand=="+" else (pos,b)); return out
            out.append((a,b))
        return []
    def suffix_after(self,pos):
        out=[]; found=False
        for a,b in self.exons:
            if not found:
                if a<=pos<=b:
                    out.append((pos,b) if self.strand=="+" else (a,pos)); found=True
                continue
            out.append((a,b))
        return out
    def cds_prefix(self,pos):
        out=[]
        for a,b in self.cds:
            if a<=pos<=b:
                out.append((a,pos) if self.strand=="+" else (pos,b)); return out
            out.append((a,b))
        return []
    def cds_suffix(self,pos):
        out=[]; found=False
        for a,b in self.cds:
            if not found:
                if a<=pos<=b:
                    out.append((pos,b) if self.strand=="+" else (a,pos)); found=True
                continue
            out.append((a,b))
        return out

def parse_blocks(path):
    out=defaultdict(list)
    with open_text(path) as h:
        for r in csv.DictReader(h,delimiter="\t"):
            r["start"],r["end"],r["index"]=int(r["genomic_start"]),int(r["genomic_end"]),int(r["block_index"]); out[r["isoform_id"]].append(r)
    for x in out.values(): x.sort(key=lambda r:r["index"])
    return out

def load_manifest(path):
    with open_text(path) as h: return {r["isoform_id"]:r for r in csv.DictReader(h,delimiter="\t")}

def load_tx(gtf,wanted):
    models={}
    with open_text(gtf) as h:
        for raw in h:
            if raw.startswith("#"): continue
            f=raw.rstrip("\n").split("\t")
            if len(f)!=9 or f[2] not in {"exon","CDS"}: continue
            a=attrs(f[8]); gene=clean(a.get("gene_name") or a.get("gene_id")); gid=clean(a.get("gene_id"));
            if gene not in wanted and gid not in wanted: continue
            tid=clean(a.get("transcript_id"));
            if not tid: continue
            m=models.setdefault(tid,Tx(tid,gene,f[0].removeprefix("chr"),f[6],clean(a.get("transcript_type") or a.get("transcript_biotype"))))
            m.tags.update(re.findall(r'tag "([^"]+)"',f[8])); interval=(int(f[3]),int(f[4]))
            (m.exons if f[2]=="exon" else m.cds).append(interval)
    by=defaultdict(list)
    for m in models.values():
        m.order()
        if m.biotype=="protein_coding" and m.cds: by[m.gene].append(m)
    for x in by.values(): x.sort(key=lambda m:(-m.priority(),m.tid))
    return by

def compatible(side,models):
    if not side:return []
    ans=[]
    for m in models:
        if m.chrom!=side[0]["chromosome"].removeprefix("chr") or m.strand!=side[0]["genomic_strand"]:continue
        n=len(side)
        for offset in range(len(m.exons)-n+1):
            ex=m.exons[offset:offset+n]
            if any(not (a<=r["start"]<=r["end"]<=b) for r,(a,b) in zip(side,ex)):continue
            # Exact observed splice boundaries; terminal partial exons are allowed.
            ok=True
            for l,r,le,rex in zip(side,side[1:],ex,ex[1:]):
                if m.strand=="+": ok &= l["end"]==le[1] and r["start"]==rex[0]
                else: ok &= l["start"]==le[0] and r["end"]==rex[1]
            if ok: ans.append(m); break
    return ans

def compatibility_diagnosis(side, models, matched):
    """Explain absence of a *single-transcript* match without relaxing it.

    A terminal-completion label only concerns the outside exon; it does not
    establish that all internal blocks belong to one annotated transcript.
    This compact diagnostic makes that distinction explicit in the result TSV.
    """
    if not side:
        return "MISSING_PARENTAL_BLOCKS"
    if matched:
        return "COMPATIBLE_SINGLE_REFERENCE_CODING_TRANSCRIPT"
    if not models:
        return "NO_PROTEIN_CODING_REFERENCE_TRANSCRIPT_FOR_GENE"
    locus = [m for m in models if m.chrom == side[0]["chromosome"].removeprefix("chr")
             and m.strand == side[0]["genomic_strand"]]
    if not locus:
        return "REFERENCE_TRANSCRIPTS_HAVE_DIFFERENT_CHROMOSOME_OR_STRAND"
    outside = []
    for block in side:
        if not any(any(a <= block["start"] <= block["end"] <= b for a, b in m.exons)
                   for m in locus):
            outside.append(str(block["index"]))
    if outside:
        return "BLOCK_OUTSIDE_ALL_REFERENCE_EXONS:index=" + ",".join(outside)
    return "BLOCK_CHAIN_NOT_IN_SINGLE_REFERENCE_TRANSCRIPT"

def facing(block,left):
    return block["end"] if (left and block["genomic_strand"]=="+") or (not left and block["genomic_strand"]=="-") else block["start"]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",type=Path,required=True);p.add_argument("--blocks",type=Path,required=True)
    p.add_argument("--gtf",type=Path,required=True);p.add_argument("--reference-fasta",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True);p.add_argument("--proteins",type=Path,required=True)
    a=p.parse_args(); manifest=load_manifest(a.manifest); blocks=parse_blocks(a.blocks)
    genes={x[k] for x in manifest.values() for k in ("left_gene","right_gene") if x.get(k)}; tx=load_tx(a.gtf,genes); ref=Fasta(a.reference_fasta)
    rows=[]; proteins=[]; stats=Counter()
    for iid,meta in manifest.items():
        bs=blocks.get(iid,[]); left=[x for x in bs if x["parental_side"]=="left"]; right=[x for x in bs if x["parental_side"]=="right"]
        lmodels, rmodels = tx.get(meta.get("left_gene"),[]), tx.get(meta.get("right_gene"),[])
        lm,rm=compatible(left,lmodels),compatible(right,rmodels)
        base={"isoform_id":iid,"sequence_scope":"LONG_READ_SUPPORTED_STRUCTURE","five_prime_completeness":meta.get("five_prime_completion",""),"three_prime_completeness":meta.get("three_prime_completion",""),"compatible_5p_transcript_count":len(lm),"compatible_3p_transcript_count":len(rm),"five_prime_reference_compatibility":compatibility_diagnosis(left,lmodels,lm),"three_prime_reference_compatibility":compatibility_diagnosis(right,rmodels,rm),"observed_nt":int(meta.get("sequence_length") or 0),"imputed_5p_nt":"","imputed_3p_nt":"","observed_fraction":"","frame_status":"FRAME_UNRESOLVED","completion_uniqueness":"UNRESOLVED","hypothesis_id":"","five_prime_transcript":"","three_prime_transcript":"","protein_sha256":"","protein_length_aa":"","distinct_completed_protein_count":"","completion_hypothesis_count":"","reason":""}
        if not lm or not rm:
            base["reason"]=("NO_COMPATIBLE_5P_AND_3P_CODING_MODEL" if not lm and not rm else
                            "NO_COMPATIBLE_5P_CODING_MODEL" if not lm else
                            "NO_COMPATIBLE_3P_CODING_MODEL")
            rows.append(base);stats[base["reason"]]+=1;continue
        hypotheses=[]
        lp,rp=facing(left[-1],True),facing(right[0],False)
        for l in lm:
            for r in rm:
                lo,ro=l.cds_offset(lp),r.cds_offset(rp)
                if lo is None or ro is None: continue
                frame="FRAME_COMPATIBLE" if (lo+1)%3==ro%3 else "FRAME_DISRUPTING"
                left_full=l.extract(ref,l.prefix_before(lp)); right_full=r.extract(ref,r.suffix_after(rp))
                cds=l.extract(ref,l.cds_prefix(lp))+r.extract(ref,r.cds_suffix(rp))
                protein=translate(cds); imp5=max(0,len(left_full)-sum(x["end"]-x["start"]+1 for x in left));imp3=max(0,len(right_full)-sum(x["end"]-x["start"]+1 for x in right))
                hypotheses.append((frame,l,r,protein,imp5,imp3))
        if not hypotheses:
            base["reason"]="RNA_JUNCTION_OUTSIDE_COMPATIBLE_PARENTAL_CDS";rows.append(base);stats[base["reason"]]+=1;continue
        by=defaultdict(list)
        for h in hypotheses: by[(h[0],hashlib.sha256(h[3].encode()).hexdigest())].append(h)
        frames={x[0] for x in hypotheses}; count=len(hypotheses); distinct=len(by)
        for n,((frame,digest),items) in enumerate(sorted(by.items()),1):
            _,l,r,protein,imp5,imp3=items[0]; obs=int(base["observed_nt"]); total=obs+imp5+imp3
            row={**base,"hypothesis_id":f"{iid}#RC{n}","five_prime_transcript":l.tid,"three_prime_transcript":r.tid,"frame_status":frame,"completion_hypothesis_count":count,"distinct_completed_protein_count":distinct,"completion_uniqueness":"UNIQUE" if count==1 else "MULTIPLE_PROTEIN_EQUIVALENT" if len(items)>1 else "TRANSCRIPT_DEPENDENT","protein_sha256":digest,"protein_length_aa":len(protein),"imputed_5p_nt":imp5,"imputed_3p_nt":imp3,"observed_fraction":round(obs/total,6) if total else "","reason":"REFERENCE_COMPLETED_FUSION_PROTEIN_CANDIDATE"}
            if len(frames)>1: row["completion_uniqueness"]="TRANSCRIPT_DEPENDENT"; row["frame_status"]="TRANSCRIPT_DEPENDENT"
            rows.append(row); proteins.append((row["hypothesis_id"],protein));stats[row["frame_status"]]+=1
    ref.close(); a.output.parent.mkdir(parents=True,exist_ok=True)
    fields=list(rows[0]) if rows else []
    with a.output.open("w",encoding="utf-8",newline="") as h: w=csv.DictWriter(h,fieldnames=fields,delimiter="\t",lineterminator="\n");w.writeheader();w.writerows(rows)
    with a.proteins.open("w",encoding="utf-8") as h:
        for name,seq in proteins:h.write(f">{name}\n{seq}\n")
    print(json.dumps({"observed_isoforms":len(manifest),"output_rows":len(rows),"reference_completed_protein_classes":len(proteins),"status_counts":stats,"output":str(a.output)},ensure_ascii=False,default=dict))
if __name__=="__main__":main()
