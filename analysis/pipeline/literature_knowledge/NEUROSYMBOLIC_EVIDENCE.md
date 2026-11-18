# 自动神经符号文献证据层

bin/neurosymbolic_evidence.py 是文献知识管线的神经符号核心。它不使用
“关键词命中即判定功能/临床关联”的内容规则，也不依赖人工审核状态。

## 职责边界

神经模型负责从**给定原文段落**输出带精确引文的结构化断言：

    fusion subject + predicate + object + polarity + certainty + evidence quote

符号层只做下列非生物学解释操作：

1. 以稳定 entity_id 对齐已知实体；
2. 验证模型返回的原文引文确实出现在提供的段落中；
3. 按 (subject, predicate, object) 聚合独立文章；
4. 同时保留肯定与否定断言，并标注 AUTO_CONFLICTING；
5. 输出可回溯到 Article → Passage → Assertion 的记录。

关系本体是有限集合，而不是一组生物学判定规则：

    ASSOCIATED_WITH_CLINICAL_CONTEXT
    ASSOCIATED_WITH_DRUG_RESPONSE
    ASSOCIATED_WITH_RESISTANCE
    ASSOCIATED_WITH_FUNCTION
    ASSOCIATED_WITH_PATHWAY
    DETECTED_IN
    MENTIONED_IN

## 自动状态

| 状态 | 含义 |
| --- | --- |
| AUTO_GROUNDED | 模型断言含有能在原文段落中精确定位的引文。 |
| AUTO_CONFLICTING | 同一主语、谓词和客体存在不同极性的自动断言。 |

这两个状态不等同于临床证据等级，也不等同于人工确认。回答层必须始终提供
独立文章数、原文路径、模型名称和冲突计数。

## 接入状态

该模块现已通过独立的 `--claim_extractor neurosymbolic` 管线模式接入，
默认的每日任务仍使用 `rules`，因此升级代码本身不会改变历史语料或现网输出。
启用神经符号模式会产生一个独立版本的 SQLite/Neo4j 投影；应先在小批量、
固定输入上评测模型调用量、原文锚定率和冲突率，再决定是否切换每日任务。
# Neural-symbolic literature evidence mode

The default pipeline remains `--claim_extractor rules` for compatibility with
existing releases.  A separate, opt-in mode produces source-grounded semantic
claims without a hand-authored biological keyword classifier:

```bash
nextflow run analysis/pipeline/literature_knowledge/main.nf \
  --claim_extractor neurosymbolic \
  --neurosymbolic_provider deepseek \
  --neurosymbolic_max_passages_per_article 3
```

`--neurosymbolic_provider ollama` is also supported for a local configured
model.  The selected client must be available.  If it fails, the run fails
explicitly; it does **not** silently substitute legacy rule-derived claims.

## Contract

The optional mode has two model stages.  First, it examines a bounded number
of source passages per article for explicitly stated fusion partners, with an
exact quotation.  Those partner strings are standardized only through the
versioned HGNC symbol/alias dictionary; ambiguous or unknown names are written
to `neural_fusion_discovery_audit.jsonl` and are never guessed into a gene pair.
Second, it sends each standardized fusion mention and source passage to the
Claim extractor, which returns predicate, polarity, certainty, discourse role,
evidence type, evidence strength, object text, exact evidence quote, and
confidence.  The symbolic layer then:

- verifies exact quotation containment in the supplied source passage;
- canonicalizes objects only against entities already present in the run;
- retains source article and passage identifiers for every claim;
- aggregates independently identified articles and preserves contradictory
  polarities as `AUTO_CONFLICTING` rather than resolving them.

`AUTO_NEURAL` is a storage provenance label retained for compatibility with
the existing claim table.  It is not a request for manual review, and this
mode contains no manual-review gate or biology-specific keyword classifier.

The optional output `neurosymbolic_evidence.jsonl` contains these aggregate
records.  `claims.jsonl` remains the stable input to the existing SQLite and
Neo4j export path.

`--neurosymbolic_discovery_max_passages_per_article` independently bounds the
first-stage model calls; it defaults to `3`, as does Claim extraction.  The
daily user service exposes the matching environment variable
`NEUROSYMBOLIC_DISCOVERY_MAX_PASSAGES_PER_ARTICLE`.
