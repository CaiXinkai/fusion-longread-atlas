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

## 当前接入状态

该模块已具备单元测试，尚未替换生产每日文献任务中的 extract_claims.py。
原因是生产接入还需要为 DeepSeek/Ollama 配置专用模型、调用预算、失败降级和
全量回归评测；在这些配置确定前，不应静默改变每日任务输出或覆盖已有语料。

后续接入会以独立 neurosymbolic 运行模式产生新版本 SQLite/Neo4j 投影，
而不是重写历史规则语料。
