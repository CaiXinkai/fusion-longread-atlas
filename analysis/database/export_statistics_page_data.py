"""Export complete cancer and normal sample statistics for the public site."""
from __future__ import annotations
import csv, gzip, json
from collections import defaultdict
from pathlib import Path
from statistics import median

ROOT=Path(__file__).resolve().parents[2]
ATLAS=ROOT/'docs/data/fusion-atlas.json'
NORMAL_META=ROOT/'analysis_WithoutNormalSample/result/04.normal_longread_annotation/00_normal_sample_metadata.tsv'
NORMAL_CALLS=ROOT/'analysis_WithoutNormalSample/result/04.normal_longread_annotation/01.normal_standardized_fusion_keys/01_high_confidence_isoform_sample_calls.tsv.gz'
OUTPUT=ROOT/'docs/data/statistics.json'
def n(v,kind=float):
    try:return kind(v or 0)
    except (TypeError,ValueError):return kind(0)
def ppm(value,mapped):return value*1_000_000/mapped if mapped else 0
def summary(rows):
    med=lambda key:median([row[key] for row in rows]) if rows else 0
    return {'samples':len(rows),'genePairs':sum(x['genePairs'] for x in rows),'breakpoints':sum(x['breakpoints'] for x in rows),'isoforms':sum(x['isoforms'] for x in rows),'medianGenePairs':med('genePairs'),'medianBreakpoints':med('breakpoints'),'medianIsoforms':med('isoforms'),'medianGenePairsPerMillion':med('genePairsPerMillion'),'medianBreakpointsPerMillion':med('breakpointsPerMillion'),'medianIsoformsPerMillion':med('isoformsPerMillion'),'medianMappingRate':med('mappingRate')}
def enrich(row):
    mapped=row['mappedReads']; row['genePairsPerMillion']=ppm(row['genePairs'],mapped);row['breakpointsPerMillion']=ppm(row['breakpoints'],mapped);row['isoformsPerMillion']=ppm(row['isoforms'],mapped);return row
def cancer_rows():
    rows=[]
    for source in json.loads(ATLAS.read_text(encoding='utf-8'))['samples']:
        mapped=n(source.get('mappedReads'),int);total=n(source.get('totalReads'),int)
        row=enrich({'id':source['id'],'cohort':'Cancer','cellLine':source.get('cellLine',''),'cancer':source.get('cancer',''),'project':source.get('project',''),'platform':source.get('platform',''),'genePairs':n(source.get('genePairs'),int),'breakpoints':n(source.get('breakpoints'),int),'isoforms':n(source.get('isoforms'),int),'totalReads':total,'mappedReads':mapped,'mappingRate':100*mapped/total if total else 0})
        if row['isoforms']>0:rows.append(row)
    return rows
def normal_rows():
    calls=defaultdict(lambda:{'genePairs':set(),'breakpoints':set(),'isoforms':set()})
    with gzip.open(NORMAL_CALLS,'rt',encoding='utf-8',newline='') as handle:
        for raw in csv.DictReader(handle,delimiter='\t'):
            item=calls[raw['sample_id']];item['genePairs'].add(raw['gene_pair_id']);item['breakpoints'].add(raw['breakpoint_id']);item['isoforms'].add(raw['feature_id'])
    rows=[]
    with NORMAL_META.open(encoding='utf-8-sig',newline='') as handle:
        for raw in csv.DictReader(handle,delimiter='\t'):
            item=calls[raw['sample_id']];mapped=n(raw.get('mapped_reads'),int);total=n(raw.get('total_reads'),int);rate=n(raw.get('mapping_rate'));rate=rate*100 if rate<=1 else rate
            row=enrich({'id':raw['sample_id'],'cohort':'Normal','cellLine':raw.get('cell_line',''),'cancer':raw.get('cancer',''),'project':raw.get('project',''),'platform':raw.get('platform',''),'genePairs':len(item['genePairs']),'breakpoints':len(item['breakpoints']),'isoforms':len(item['isoforms']),'totalReads':total,'mappedReads':mapped,'mappingRate':rate})
            if row['isoforms']>0:rows.append(row)
    return rows
def main():
    rows=cancer_rows()+normal_rows();by_cohort=defaultdict(list);by_cancer=defaultdict(list)
    for row in rows:by_cohort[row['cohort']].append(row);by_cancer[(row['cohort'],row['cancer'] or 'Unspecified')].append(row)
    cohorts=[]
    for cohort in ('Cancer','Normal'):
        items=by_cohort[cohort];item={'cohort':cohort,**summary(items)};item['cellLines']=len({x['cellLine'] for x in items if x['cellLine']});item['cancerTypes']=len({x['cancer'] for x in items if x['cancer']});cohorts.append(item)
    groups=[{'cohort':cohort,'cancer':cancer,**summary(items)} for (cohort,cancer),items in by_cancer.items()]
    groups.sort(key=lambda x:(x['cohort']!='Cancer',-x['samples'],x['cancer']));rows.sort(key=lambda x:(x['cohort']!='Cancer',-x['isoforms'],x['id']))
    output={'meta':{'sources':['docs/data/fusion-atlas.json','analysis_WithoutNormalSample/result/04.normal_longread_annotation/00_normal_sample_metadata.tsv']},'summary':{'samples':len(rows),'cohorts':cohorts},'byCancer':groups,'samples':rows}
    OUTPUT.write_text(json.dumps(output,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
if __name__=='__main__':main()
