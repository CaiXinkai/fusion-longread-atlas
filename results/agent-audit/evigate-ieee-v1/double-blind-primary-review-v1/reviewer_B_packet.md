# Independent blinded review: fusion-to-cancer primary evidence

You are reviewing raw literature evidence, not model output. For each case, determine whether the passage directly supports an association between the stated fusion and a cancer context.

Do not use any external graph label, prior answer, or model output. You may use the title and source identifier only to locate the source if needed.

For each case, fill exactly one row in the paired TSV file:
- status: DIRECT, CONFLICTING, or INSUFFICIENT
- cancer_context: your normalized cancer name, or blank when INSUFFICIENT
- support_quote: shortest exact phrase supporting the decision
- confidence: high, medium, or low
- notes: ambiguity, citation issue, or reason for rejection

DIRECT requires a direct fusion-to-cancer link in the supplied source text. Do not infer from a gene name, an assay, a comparison, or background epidemiology.


Reviewer ID: B

---

## Case P01
Target fusion: ASPSCR1|TFE3
Source title: The der(17)t(X;17)(p11;q25) of human alveolar soft part sarcoma fuses the TFE3 transcription factor gene to ASPL, a novel gene at 17q25.
PMID: 11244503; DOI: 10.1038/sj.onc.1204074

Source passage:
> Reverse transcriptase PCR using a forward primer from ASPL and a TFE3 exon 4 reverse primer detected an ASPL-TFE3 fusion transcript in all ASPS cases (12/12: 9 type 1, 3 type 2)

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P04
Target fusion: EML4|ALK
Source title: Identification of the transforming EML4-ALK fusion gene in non-small-cell lung cancer.
PMID: 17625570; DOI: 10.1038/nature05945

Source passage:
> The EML4-ALK fusion transcript was detected in 6.7% (5 out of 75) of NSCLC patients examined

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P05
Target fusion: ETV6|NTRK3
Source title: Mammary analogue secretory carcinoma of salivary glands, containing the ETV6-NTRK3 fusion gene: a hitherto undescribed salivary gland tumor entity.
PMID: 20410810; DOI: 10.1097/pas.0b013e3181d9efcc

Source passage:
> ETV6-NTRK3 gene rearrangements were proven in all 3 tested cases of mammary secretory carcinoma

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P09
Target fusion: SS18|SSX1
Source title: Detection of SS18-SSX fusion transcripts in formalin-fixed paraffin-embedded neoplasms: analysis of conventional RT-PCR, qRT-PCR and dual color FISH as diagnostic tools for synovial sarcoma.
PMID: 17334349; DOI: 10.1038/modpathol.3800761

Source passage:
> SS18-SSX1 was present in 56 monophasic and 18 biphasic synovial sarcoma

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P07
Target fusion: MYB|NFIB
Source title: Analysis of MYB expression and MYB-NFIB gene fusions in adenoid cystic carcinoma and other salivary neoplasms.
PMID: 21572406; DOI: 10.1038/modpathol.2011.86

Source passage:
> MYB-NFIB fusion transcript was detected in 25 of 29 (86%) frozen adenoid cystic carcinoma tumor samples

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P08
Target fusion: PML|RARA
Source title: [Detection and quantification of aberrant leukemia fusion gene by real-time RT-PCR].
PMID: 19698240; DOI: not listed

Source passage:
> The PML/RARalpha transcripts were detected in 7 (77.8%) out of 9 APL patients

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P06
Target fusion: FGFR3|TACC3
Source title: The tumorigenic FGFR3-TACC3 gene fusion escapes miR-99a regulation in glioblastoma.
PMID: 23298836; DOI: 10.1172/JCI67144

Source passage:
> discovered FGFR3-TACC3 fusions in 4 of 48 glioblastoma samples from patients both of mixed European and of Asian descent

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P02
Target fusion: COL1A1|PDGFB
Source title: Detection of COL1A1-PDGFB fusion transcripts in dermatofibrosarcoma protuberans by reverse transcription-polymerase chain reaction using archival formalin-fixed, paraffin-embedded tissues.
PMID: 10565681; DOI: 10.1097/00019606-199909000-00002

Source passage:
> The COL1A1-PDGFB fusion transcripts could be detected in 10 of 12 paraffin-embedded DFSP tumor specimens (83%).

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---

## Case P03
Target fusion: CRTC1|MAML2
Source title: Clinicopathological significance of the CRTC3-MAML2 fusion transcript in mucoepidermoid carcinoma.
PMID: 19749740; DOI: 10.1038/modpathol.2009.126

Source passage:
> Of 101 cases of mucoepidermoid carcinoma, 34 (34%) and 6 (6%) were positive for CRTC1-MAML2 and CRTC3-MAML2 fusion transcripts.

Decision to enter in TSV: status; cancer_context; support_quote; confidence; notes.

---
