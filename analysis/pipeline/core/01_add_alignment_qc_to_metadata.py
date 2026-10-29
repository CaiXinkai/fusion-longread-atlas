#!/usr/bin/env python3
"""00. Add BAM-alignment QC to data/样本信息.xlsx and export canonical metadata.

Usage: python 00.add_alignment_qc_to_sample_metadata.py [project_root] [output_dir]

The workbook is the sole sample-inclusion authority. Reports not represented in
the workbook are audited but never added. Workbook samples without a usable
report remain in the table and are marked as pending QC.
"""
from __future__ import annotations
import csv, re, shutil, sys
from collections import Counter
from datetime import datetime
from pathlib import Path
try:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
except ImportError as exc:
    raise SystemExit("Missing openpyxl; install with: pip install openpyxl") from exc

QC_COLUMNS = ["total_reads", "mapped_reads", "mapping_rate", "bam_size",
 "alignment_qc_status", "alignment_qc_reason", "alignment_report_found",
 "alignment_report_path", "alignment_completed_at", "alignment_elapsed",
 "input_fastq", "output_bam", "reference_mmi"]

def clean(x): return "" if x is None else str(x).strip()
def find_root(arg):
    here = Path(__file__).resolve()
    candidates = ([Path(arg)] if arg else []) + [here.parents[3], Path.cwd()]
    for root in candidates:
        if (root / "data" / "样本信息.xlsx").is_file(): return root.resolve()
    raise SystemExit("Cannot locate project root containing data/样本信息.xlsx; pass it as argument 1")
def first(lines, *keys):
    p = re.compile(rf"^\s*(?:{'|'.join(re.escape(key) for key in keys)}):\s*(.*?)\s*$", re.I)
    for line in lines:
        m = p.match(line)
        if m: return m.group(1).strip()
    return ""
def number(x):
    try: return float(re.sub(r"[,%\s]", "", x or ""))
    except ValueError: return None
def parse_report(path):
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    sample = first(lines, "sample_id", "样本ID") or re.sub(r"_alignment_report\.txt$", "", path.name, flags=re.I)
    total, mapped, rate = number(first(lines, "total_reads", "总读数")), number(first(lines, "mapped_reads", "比对上的读数")), number(first(lines, "mapping_rate", "比对率"))
    if rate is None and total and mapped is not None: rate = 100 * mapped / total
    return {"sample_id": sample, "total_reads": int(total) if total is not None else None,
      "mapped_reads": int(mapped) if mapped is not None else None, "mapping_rate": rate,
      "bam_size": first(lines, "bam_size", "BAM文件大小"), "alignment_qc_status": first(lines, "qc_status"),
      "alignment_qc_reason": first(lines, "qc_reason"),
      "alignment_report_found": "TRUE",
      "alignment_report_path": str(path.resolve()), "alignment_completed_at": first(lines, "completed_at", "完成时间"),
      "alignment_elapsed": first(lines, "elapsed", "比对耗时"), "input_fastq": first(lines, "input_fastq", "输入文件"),
      "output_bam": first(lines, "output_bam", "输出BAM"), "reference_mmi": first(lines, "reference_mmi", "参考基因组")}
def write_tsv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as h:
        w = csv.DictWriter(h, delimiter="\t", fieldnames=fields, extrasaction="ignore"); w.writeheader(); w.writerows(rows)

def main():
    root = find_root(sys.argv[1] if len(sys.argv) > 1 else None)
    out = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else root / "analysis" / "result" / "00.sample_metadata"
    out.mkdir(parents=True, exist_ok=True)
    workbook, report_dir = root / "data" / "样本信息.xlsx", root / "data" / "bam_report"
    parsed = [parse_report(p) for p in sorted(report_dir.rglob("*_alignment_report.txt"))] if report_dir.is_dir() else []
    counts = Counter(r["sample_id"].upper() for r in parsed if r["sample_id"]); duplicates = {s for s,n in counts.items() if n > 1}
    parsed.sort(key=lambda r: (r["sample_id"].upper(), -(r["mapped_reads"] or -1)))
    reports = {}
    for r in parsed: reports.setdefault(r["sample_id"].upper(), r)
    wb = openpyxl.load_workbook(workbook); ws = wb[wb.sheetnames[0]]
    headers = [clean(c.value) for c in ws[1]]
    if "Sample ID" not in headers: raise SystemExit("Workbook must contain a 'Sample ID' column")
    id_col = headers.index("Sample ID") + 1
    ids = [clean(ws.cell(r,id_col).value) for r in range(2,ws.max_row+1) if clean(ws.cell(r,id_col).value)]
    dup_ids = [s for s,n in Counter(x.upper() for x in ids).items() if n > 1]
    if dup_ids: raise SystemExit("Duplicate Sample ID values in workbook: " + ", ".join(dup_ids[:20]))
    for f in QC_COLUMNS:
        if f not in headers: headers.append(f); ws.cell(1,len(headers),f)
    hm = {x:i+1 for i,x in enumerate(headers)}
    for row in range(2,ws.max_row+1):
        sample = clean(ws.cell(row,id_col).value)
        if not sample: continue
        report = reports.get(sample.upper())
        for f in QC_COLUMNS: ws.cell(row,hm[f], report.get(f) if report else ("FALSE" if f == "alignment_report_found" else None))
        ws.cell(row,hm["mapping_rate"]).number_format = "0.00"
    for c in ws[1]:
        c.font=Font(bold=True,color="FFFFFF"); c.fill=PatternFill("solid",fgColor="4472C4"); c.alignment=Alignment(horizontal="center")
    ws.freeze_panes="A2"; ws.auto_filter.ref=ws.dimensions
    for col in range(1,ws.max_column+1):
        vals=[clean(ws.cell(r,col).value) for r in range(1,min(ws.max_row,100)+1)]
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width=min(55,max(10,max(map(len,vals),default=10)+2))
    backup=out/"样本信息.before_alignment_qc.xlsx"
    if not backup.exists(): shutil.copy2(workbook,backup)
    temp=out/"样本信息.with_alignment_qc.tmp.xlsx"; wb.save(temp); openpyxl.load_workbook(temp,read_only=True).close()
    shutil.copy2(temp,workbook); shutil.copy2(temp,out/"样本信息.with_alignment_qc.xlsx"); temp.unlink()
    wv=openpyxl.load_workbook(workbook,read_only=True,data_only=True); sh=wv[wv.sheetnames[0]]
    final_headers=[clean(c.value) for c in sh[1]]; canonical=[]
    for values in sh.iter_rows(min_row=2,values_only=True):
        raw=dict(zip(final_headers,values)); sample=clean(raw.get("Sample ID"))
        if not sample: continue
        tag=clean(raw.get("tag")).lower(); cohort="Cancer" if tag=="cancer" else "Normal" if tag=="normal" else clean(raw.get("tag"))
        canonical.append({"sample_id":sample,"cohort":cohort,"cell_line":clean(raw.get("Cell line")) or "Unspecified",
          "cancer":clean(raw.get("Cancer type")) or "Unspecified","project":clean(raw.get("Project")) or "Unspecified",
          "platform":clean(raw.get("Sequencing platform")) or clean(raw.get("Instrument")) or "Unspecified",
          "instrument":clean(raw.get("Instrument")),"database":clean(raw.get("Platform")),"sex":clean(raw.get("Sex")),
          "selection":clean(raw.get("Selection")),"cellosaurus":clean(raw.get("cellosaurus")),
          **{f:raw.get(f) for f in QC_COLUMNS}})
    wv.close(); fields=["sample_id","cohort","cell_line","cancer","project","platform","instrument","database","sex","selection","cellosaurus"]+QC_COLUMNS
    write_tsv(out/"00_sample_metadata.tsv",canonical,fields)
    known={x.upper() for x in ids}; report_fields=["sample_id"]+QC_COLUMNS
    write_tsv(out/"00_duplicate_alignment_reports.tsv",[r for r in parsed if r["sample_id"].upper() in duplicates],report_fields)
    write_tsv(out/"00_unmatched_alignment_reports.tsv",[r for r in parsed if r["sample_id"].upper() not in known],report_fields)
    write_tsv(out/"00_samples_without_alignment_report.tsv",[r for r in canonical if clean(r["alignment_report_found"]).upper()!="TRUE"],fields)
    summary=[{"metric":"workbook_samples","value":len(canonical)},{"metric":"cancer_samples","value":sum(r["cohort"]=="Cancer" for r in canonical)},
      {"metric":"normal_samples","value":sum(r["cohort"]=="Normal" for r in canonical)},
      {"metric":"samples_with_usable_alignment_report","value":sum(clean(r["alignment_report_found"]).upper()=="TRUE" for r in canonical)},
      {"metric":"samples_without_usable_alignment_report","value":sum(clean(r["alignment_report_found"]).upper()!="TRUE" for r in canonical)},
      {"metric":"unmatched_alignment_report_files","value":sum(r["sample_id"].upper() not in known for r in parsed)},
      {"metric":"generated_at","value":datetime.now().isoformat(timespec="seconds")}]
    write_tsv(out/"00_metadata_audit.tsv",summary,["metric","value"])
    print(f"Completed: {out}"); print(f"Workbook samples: {len(canonical)}; usable reports: {summary[3]['value']}; pending reports: {summary[4]['value']}")
if __name__=="__main__": main()
