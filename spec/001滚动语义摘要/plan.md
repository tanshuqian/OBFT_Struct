# 切片+动态语义摘要：长距离一致性优化（滚动摘要 + 通用一致性守卫）

## Context

当前管线为保证响应速度，把对话按 4 非空行/重叠 1 行切片（`code/main_struct.py:205-214`），逐片**独立无上下文**调用 LLM（`code/llm_extractor.py:50-80`，messages 只有 `[system, {chunk_text}]`），跨切片合并靠状态机硬编码规则（`code/stage2_4_after_llm.py:28-200`）。长距离语义断裂的本质：**每个切片的 LLM 看不到前文**，因此"前后孕周不一致取哪个""那个也是指什么""上次有高血压这次算不算当前高血压"全都无法在语义层解决，只能靠"后片覆盖"等顺序规则硬扛。8.21 报告的孕周不一致主要来自"同患者跨 ASR 片段"形态（0812UnitTest 每个 JSON 是独立 session，完全不合并）。

**思路（用户确认）**：把 LLM 的**长距离语义理解能力用在抽取当下**——每个切片抽取时注入 **LLM 维护的滚动语义摘要**（对话记忆），模型带着对前文的理解抽取本片，语义消歧发生在抽取时；会话末**无 LLM 调用**。

**规则层定位**：规则层不是"逐字段 badcase 补丁"，而是**配置驱动的通用一致性守卫**——一套路由规则 + 一个覆盖守卫函数 + 一张配置表，**所有字段统一走同一代码路径**，新增字段只加配置行不改代码。孕周只是配置表里的一行，不存在散落各处、硬编码 key 的专用逻辑。

**已确认决策**：
1. 作用范围：单会话内跨切片 + 同患者跨片段都做（跨片段=通用会话聚合，非字段专用）；
2. 摘要来源：LLM 滚动语义摘要（每片段抽取后 +1 次小调用刷新，max_tokens≈256，接受延迟 +30%~60%）；
3. 会话末：无 LLM 调用；
4. prompt 最小改动：新增 1 个摘要 prompt 文件；user_prompt 加 `{summary}` 占位；抽取 system prompt 只加 1 条语义规则；
5. 下游零影响：`postStruct` schema 不变、每文件自含、写盘即终值；`entity` 原样保留；分组为可选 CLI 开关（默认关）。

**核心数据流**（每片段）：

```
S_{n-1}（滚动摘要，首片为空）
   │  注入 user prompt：{summary} + 本片对话
   ▼
extract → tags → route_and_transform（通用历史提及路由）→ _apply_patch（通用覆盖守卫）
   │
   ▼
S_n = update_summary(S_{n-1}, 本片对话)   # +1 次小 LLM 调用（纯文本输出，非 JSON）
   │
   ▼ 下一个片段
```

**硬约束**：`MedicalRecordState.to_output_dict()` Java 契约不变；`LLMExtractor.extract` 向后兼容（llm_layer_test.py 也调用）；现有 113 测试全绿；摘要 ≤~200 字；离线测试不依赖真实 LLM（复用 `tests/test_pipeline_offline_e2e.py:75-127` 的 `_FakeCreate` 模式）。

---

## 阶段 1：滚动语义摘要机制（核心）

### 1.1 摘要维护 prompt — 新增 `prompt/summarize_context.txt`

```
你是产科门诊对话的语义记忆维护器。给定【前文语义记忆】与【最新对话片段】，
输出更新后的语义记忆，直接输出记忆文本（禁止 JSON、禁止其他格式），不超过200字。

记忆必须包含（如有）：
1. 已确认的关键事实：当前孕周、末次月经、预产期、孕次产次、确诊疾病、过敏史、
   孕产史事件等（保留数值）；
2. 悬而未决的指代：如"那个/它/上次那个"实际指代的对象；
3. 关键事件的时间顺序与最新状态（如"医生已开B超单"）。

必须丢弃：寒暄客套、已解决的问诊细节、重复内容、与医疗事实无关的闲聊。
若【前文语义记忆】为空，仅从最新片段生成。

【前文语义记忆】
{summary}

【最新对话片段】
{chunk_text}
```

摘要为**纯文本**（不做 JSON 解析，无解析失败风险）；滚动压缩——每次拿旧摘要+新片段重写，长度有上限，不无限增长。

### 1.2 摘要调用 — `code/llm_extractor.py` 新增

```python
SUMMARY_PROMPT_FILE = os.getenv("LLM_SUMMARY_PROMPT_FILE",
    os.path.join(os.path.dirname(__file__), "..", "prompt", "summarize_context.txt"))
SUMMARY_MAX_TOKENS = int(os.getenv("LLM_SUMMARY_MAX_TOKENS", "256"))

def update_summary(self, old_summary: str, fragment_text: str) -> tuple[str, float]:
    # temperature=0.0, max_tokens=SUMMARY_MAX_TOKENS, stop_token_ids=[151645]
    # 输出取 content.strip()；异常时返回 (old_summary, elapsed) 并打日志——摘要失败不影响抽取
```

初始化 `summary = ""`；`update_summary("", chunk)` 即首片记忆生成。

### 1.3 注入 — `prompt/user_prompt.txt` + `extract` 签名

`user_prompt.txt` 改为两行：`{summary}` + `{chunk_text}`。

```python
def extract(self, chunk_text: str, return_raw: bool = False,
            *, summary_text: str | None = None) -> tuple:
```

新增 `_render_summary_block(summary_text)`：摘要非空时输出

```
## 前文对话语义记忆（仅供消歧，不是本片事实来源）
{summary}
【使用约束】以上记忆仅用于理解上下文与消歧：不要重复输出其中已有事实，也不得因其放弃提取本片明确陈述的事实。
## 本片对话
```

单遍正则替换 `\{(summary|chunk_text)\}`（防 chunk/摘要文本里的同名占位符二次替换）；`summary_text` 为空时渲染结果与旧模板**逐字符一致**（旧调用方与 `main.py` 零影响）。`extract` 内部保留 `dedup_extracted_tags`（`llm_extractor.py:77`）。

### 1.4 抽取 system prompt 最小新增（1 条规则）

在 `prompt/extract_prompt_up_0911_role.txt:91` 之后（"五、特殊字段规则"内）插入：

```
**当前状态 vs 历史提及**：key 对应的状态型/单值字段仅记录**本次就诊当前状态**（如"现在32周""这次血压120"）；若为既往史实、既往产检或医生引述的历史信息（"既往/历史/上次/之前/当时/此前/上一胎"等），term 必须标明历史语义（如"患者既往妊娠30周时"），value 写该历史值。语义记忆中已有的信息只是背景，不代表本片事实；本片未明确陈述的内容不得输出，也不得因记忆放弃提取本片明确陈述的事实。
```

只改这一处，不加示例/自检项。规则表述为**全字段通用**（状态型/单值字段），不点名孕周——消歧责任在模型与配置表，不在逐字段 prompt。

### 1.5 编排 — `code/main_struct.py`

把 `process_raw_session`（`:216-254`）拆为：
- `process_fragment(state_key, full_text, *, source_file=None, fragment_index=0) -> (llm_time, tags)`：逐切片：
  1. `summary = self._rolling_summary.get(state_key, "")`（若启用摘要）；
  2. `extract(chunk, summary_text=summary)`；
  3. dov 推断（仅 `state.dov is None` 时，`:234-238` 语义不变）→ `route_and_transform` + `_apply_patch`；
  4. `self._rolling_summary[state_key] = self.llm.update_summary(summary, chunk)[0]`，耗时计入 `llm_time`。
- `_finalize_session_state(state)`：主诉兜底（`:248-251` 迁入）。
- `process_raw_session` 保留原签名/返回值 `(llm_time, all_tags)`，内部调 `process_fragment` + `_finalize_session_state`。
- `MainStructEngine.__init__` 增加 `enable_summary: bool = True`；`init_session` 覆盖父类方法重置 `self._rolling_summary[state_key] = ""`。

### 1.6 阶段 1 测试

新增 `tests/test_rolling_summary.py`（假 LLM 按 system prompt 含"语义记忆维护器"或 `max_tokens==256` 区分摘要调用，按 `max_tokens==512` 区分抽取调用）：
- 首片抽取 prompt 无摘要块；第二片 prompt 含前片生成的记忆文本；
- 摘要调用顺序：每片抽取后紧跟一次摘要刷新，且传入旧摘要+本片文本；
- 摘要调用失败 → 沿用旧摘要、抽取不中断；
- `extract` 无 summary 时与旧渲染逐字符一致；`return_raw` 仍三元组；
- 指代场景：片 1 "肚子一阵阵痛"、片 2 "那个也是"，断言片 2 的抽取 prompt 含记忆中的"腹痛"指代信息。

更新既有：
- `tests/test_overlap_chunking.py` stub `extract` 加 `summary_text=None`；
- `tests/test_pipeline_offline_e2e.py` 的 `_FakeCreate`/`_AlwaysFakeCreate` 关键词匹配前先 `content.split("## 本片对话")[-1]` 剥离摘要块；其假 LLM 需同时处理摘要调用（返回简单文本）。

---

## 阶段 2：通用一致性守卫层（配置驱动，全字段同一代码路径）

**原则**：所有字段共用一套路由规则 + 一个守卫函数 + 一张配置表。孕周/血压/体重/高血压/糖尿病……一律是配置表数据行，无任何硬编码字段名分支。新增字段 = 加一行配置，零代码改动。

### 2.1 配置表 — `code/mapping_dicts.py` 增加（纯数据）

```python
# 时间语义标记（历史 vs 当前），通用词表
TEMPORAL_MARKERS = {
    "historical": ("既往", "历史", "以前", "曾经", "前次", "此前", "当时",
                   "上次", "之前", "上一胎", "上次怀孕", "上次妊娠"),
    "current": ("现在", "目前", "今天", "此次", "这次", "本次", "当前", "现孕", "本孕"),
}

# 当前状态型字段：命中"历史提及路由"的目标集合（标量与三态统一一个入口）
# kind: "scalar" → 单值字段；"status" → StatusDetail 三态字段
CURRENT_STATE_FIELDS = {
    # root 标量
    ("root", "gwov"): {"kind": "scalar", "label": "孕周"},
    ("root", "age"): {"kind": "scalar", "label": "年龄"},
    ("root", "eddAge"): {"kind": "scalar", "label": "预产期年龄"},
    ("root", "bmi"): {"kind": "scalar", "label": "BMI"},
    # 日期
    ("hpi", "lmp"): {"kind": "scalar", "label": "末次月经"},
    ("hpi", "edd"): {"kind": "scalar", "label": "预产期"},
    ("hpi", "sureEdd"): {"kind": "scalar", "label": "核定预产期"},
    # 体格检查数值
    ("physicalExamination", "systolic"): {"kind": "scalar", "label": "收缩压"},
    ("physicalExamination", "diastolic"): {"kind": "scalar", "label": "舒张压"},
    ("physicalExamination", "systolic2"): {"kind": "scalar", "label": "收缩压2"},
    ("physicalExamination", "diastolic2"): {"kind": "scalar", "label": "舒张压2"},
    ("physicalExamination", "pulse"): {"kind": "scalar", "label": "脉搏"},
    ("physicalExamination", "heartrate"): {"kind": "scalar", "label": "心率"},
    ("physicalExamination", "preheight"): {"kind": "scalar", "label": "孕前身高"},
    ("physicalExamination", "preweight"): {"kind": "scalar", "label": "孕前体重"},
    ("physicalExamination", "weight"): {"kind": "scalar", "label": "体重"},
    ("gynecologicalExamination", "fundalHeight"): {"kind": "scalar", "label": "宫高"},
    ("gynecologicalExamination", "waistHip"): {"kind": "scalar", "label": "腹围"},
    # 三态状态字段（历史提及不得置为当前阳性/阴性）
    ("pmh", "hypertension"): {"kind": "status", "label": "高血压"},
    ("pmh", "diabetes"): {"kind": "status", "label": "糖尿病"},
    ("pmh", "thyroidDisease"): {"kind": "status", "label": "甲状腺疾病"},
    ("pmh", "cardiacDisease"): {"kind": "status", "label": "心脏病"},
    ("pmh", "infectiousHistory"): {"kind": "status", "label": "传染病史"},
    ("pmh", "allergyDrug"): {"kind": "status", "label": "药物过敏"},
    ("pmh", "operationHistory"): {"kind": "status", "label": "手术史"},
    ("fh", "diabetes"): {"kind": "status", "label": "家族糖尿病"},
    ("fh", "hypertension"): {"kind": "status", "label": "家族高血压"},
}

# 覆盖守卫规则：scalar 字段被不同值覆盖前，先做确定性校验（缺省 = last-wins 现状行为）
SCALAR_GUARD_RULES = {
    ("root", "gwov"):      {"cross": "ga_vs_dates", "tolerance_days": 14},
    ("hpi", "lmp"):        {"cross": "before_dov"},
    ("hpi", "edd"):        {"cross": "after_lmp_within_term"},
    ("root", "age"):       {"range": (12, 60)},
    ("physicalExamination", "preweight"): {"range": (30, 150)},
    ("physicalExamination", "weight"):    {"range": (30, 150)},
    # 未列出的字段：无守卫，维持现状后片覆盖
}
```

### 2.2 通用历史提及路由 — `code/mapping.py`（一套代码路径，全字段共用）

新增两个通用函数：

```python
def resolve_field_target(key: str) -> tuple[str, str] | None:
    """key → (domain, field)，复用 SCHEMA_MAP_EXPANDED 精确映射。"""
    path = SCHEMA_MAP_EXPANDED.get(_normalize_medical_terms(key))
    if not path:
        return None
    domain, _, field = path.rpartition(".")
    return (domain, field)

def is_historical_mention(text: str) -> bool:
    """历史标记且无当前标记 → True；两者兼有时当前语义优先。"""
    if any(m in text for m in TEMPORAL_MARKERS["current"]):
        return False
    return any(m in text for m in TEMPORAL_MARKERS["historical"])
```

标签循环内（`mapping.py:899` 归一化之后、所有特殊规则与 `SCHEMA_MAP` 之前）插入**一条**通用路由：

```python
target = resolve_field_target(key)
if target and target in CURRENT_STATE_FIELDS and is_historical_mention(
        f"{term_text} {val} {raw_text}"):
    # 历史提及不得写入当前状态字段；统一路由到该域 otherNote（幂等追加）
    note = str(term_text or val or raw_text).strip()
    if val and str(val) not in note:
        note = f"{note}（{val}）"
    patch_data[target[0]]["otherNote"] = _append_text(
        patch_data[target[0]].get("otherNote"), f"历史提及[{CURRENT_STATE_FIELDS[target]['label']}]：{note}")
    continue
```

- 孕周/血压/体重/三态字段**走同一条规则**：历史提及进域 otherNote，不进当前字段。
- 已知边界（写进测试）："上次产检30周"（本次妊娠）被路由到 otherNote 不覆盖当前值——对当前状态字段选择正确。
- 不命中 `CURRENT_STATE_FIELDS` 的字段（Note/列表/OBH/fetusExam 等）行为完全不变。

### 2.3 通用覆盖守卫 — `code/stage2_4_after_llm.py`（一个函数，配置驱动）

在 `_apply_patch` 写标量前（root 循环 `:188-192` 与 domain 循环的 setattr 处）统一调用：

```python
CROSS_CHECKERS = {
    # 孕周 vs 末次月经/预产期推算（±tolerance 天）
    "ga_vs_dates": lambda state, incoming, rule: _ga_consistent(state, incoming, rule["tolerance_days"]),
    "before_dov": lambda state, incoming, rule: _date_before(state.dov, incoming),
    "after_lmp_within_term": lambda state, incoming, rule: _date_after(state.hpi.lmp, incoming) and _within_term(state.dov, incoming),
}

def _overwrite_guard(state, domain: str, field: str, incoming) -> str | None:
    """返回应保留的值；None = 允许覆盖（现状 last-wins）。
    只在 existing 与 incoming 均为非空且不同时介入。"""
    existing = getattr(state, field) if domain == "root" else getattr(getattr(state, domain), field)
    if existing is None or incoming is None or existing == incoming:
        return None
    rule = SCALAR_GUARD_RULES.get((domain, field))
    if not rule:
        return None
    if "range" in rule and not (rule["range"][0] <= _to_number(incoming) <= rule["range"][1]):
        _log_guard(state, domain, field, existing, incoming, "range_reject")
        return existing
    if "cross" in rule:
        checker = CROSS_CHECKERS.get(rule["cross"])
        if checker is not None:
            keep_existing = not checker(state, incoming, rule) and checker(state, existing, rule)
            if keep_existing:
                _log_guard(state, domain, field, existing, incoming, "cross_consistency")
                return existing
    return None  # 证据不足 → 维持现状 last-wins（不差于当前行为）
```

- 守卫函数**无任何字段名分支**：行为完全由 `SCALAR_GUARD_RULES` 配置 + 少量通用 checker 决定。
- 新增字段守卫 = 配置表加一行（range 或 cross）；新增一致性维度 = 注册一个新 checker。
- 日期解析/数值归一复用 `mapping.py` 现有类型转换（`_parse_number`、date_fields 转换逻辑抽取为可复用小函数）。

### 2.4 通用一致性日志 — `output_dir/consistency_log.jsonl`（纯 sidecar）

每行：`{session_id, domain, field, label, existing, incoming, decision, reason, chunk_index, fragment_index, source_file}`。记录历史提及路由、守卫裁决、摘要调用失败。不进任何下游字段。

### 2.5 阶段 2 测试 — `tests/test_consistency_layer.py`（跨字段参数化，非孕周专属）

- 历史提及路由：参数化覆盖多个字段——孕周"上次30周"、血压"上次量120"、高血压"以前有高血压现在没有"、糖尿病"上次查血糖高"→ 各自进域 otherNote、当前字段不写入；
- 当前标记不路由："现在32周""这次血压120"正常写入；
- 边界："上次产检30周"（本次妊娠）路由 otherNote 不覆盖当前值；
- 守卫：孕周 EDD 一致性（30+0 vs 32+0 由日期证据裁决）；范围守卫（体重 18kg 被拒、150kg 被拒）；无配置字段 last-wins；证据不足 last-wins；
- 一致性日志落盘断言（通用字段结构）；
- **回归**：现有 113 用例全绿（含既有孕周相关测试——若旧测试依赖"后片覆盖"，在无配置证据场景下守卫返回 None，行为不变）。

---

## 阶段 3：通用会话聚合基础设施（跨片段，无字段专用逻辑）

### 3.1 新增 `code/session_aggregation.py`（独立模块，engine 只暴露原语）

```python
def enrich_session_metadata(sessions: list[dict]) -> list[dict]:
    """为 JSON 目录 session 补内存元数据：patient_id/visit_date/part_index/segment_start。
    解析规则：patient_id=文件名 ^(\d+)_ 前缀；visit_date=^\d+_(\d{8})_；
    part_index=_part(\d+)_（缺省 10^6）；segment_start=meta.segmentStart 优先，
    否则文件名 seg_(\d+)-(\d+)（缺省 0.0）。不回写源 JSON。"""

def group_sessions_by_patient(sessions: list[dict]) -> list[tuple[str, list[dict]]]:
    """按 patient_id 聚合；同患者多 visit_date 按日期拆组（key=patient#date，防跨就诊合并）；
    无 patient_id 者 key=f"file:{session_id}" 单独成组；
    组内按 (part_index, segment_start, session_id) 排序。"""

def run_grouped_sessions(engine, sessions, *, output_dir: Path, dov: str | None = None):
    """通用编排：init_session → 逐片段 engine.process_fragment（滚动摘要与 state 随组流转）
    → engine._finalize_session_state → 逐文件回写。不含任何字段名/医疗逻辑。"""
```

- `session_aggregation.py` 只依赖 engine 的三个原语（`init_session`/`process_fragment`/`_finalize_session_state`）+ `state_buffer`，**零医疗字段知识**——分组、排序、快照、回写全部通用。
- `main_struct.py` 的 `_parse_json_directory`（`:72-91`）调用 `enrich_session_metadata`；`main()` 加一个 CLI 分支调用 `run_grouped_sessions`。

### 3.2 回写语义（写盘即终值，无事后改写）

- 每文件 `entity` = 该文件自己的去重 tags（原样）；
- 每文件 `postStruct` = **处理到该片段时的状态快照**（`sessionId` 覆盖为该文件自己的 id，不泄漏组 key）；最后一个片段自然承载组最终状态；
- 片段处理完立即回写该片段，不缓冲不重写——下游逐文件读取逻辑零变化，无需 manifest。

### 3.3 CLI — `main_struct.py:257-270`

新增 `--group-by-patient`（JSON 目录模式按患者分组）、`--disable-summary`。默认全关分组/开摘要 → 不传新参数时行为与现状一致（回归安全）。

### 3.4 阶段 3 测试 — `tests/test_patient_grouping.py`（全 tmp_path，通用断言）

- 分组与排序（多种文件名形态参数化）；无前缀文件单独成组；同患者多日期拆组；
- 跨片段 state/dov/滚动摘要流转（第二片段假 LLM 断言抽取 prompt 含第一片段生成的记忆）；
- 增量快照：每文件 postStruct = 处理到该片段的状态（用多个不同字段验证，非孕周专属）；最后文件承载组最终状态；
- 写盘即终值（无二次改写）；entity 原样断言；
- `session_aggregation` 模块不含字段名（抽查：`run_grouped_sessions` 源码中无任何医疗字段字面量——用 ast 断言）。

---

## 验证

```bash
cd D:\Python\OBFT\PostStruct2.0_14B
# 分阶段回归
python -m pytest tests/test_rolling_summary.py tests/test_consistency_layer.py -v
python -m pytest tests/test_patient_grouping.py -v
python -m pytest tests/ -q          # 113 现有用例 + 新增用例全绿（含 skip/deselect 口径）

# 真实数据验证（在副本上跑，不污染 data/input）
cp -r data/input/0812UnitTest /tmp/0812UnitTest_run
python code/main_struct.py --input /tmp/0812UnitTest_run --group-by-patient --print-raw
python code/main_struct.py --input /tmp/0812UnitTest_run --group-by-patient --disable-summary   # 摘要消融
python code/main_struct.py --input /tmp/0812UnitTest_run                                        # 无分组基线
```

验收：3 个患者组最终 `postStruct` 无矛盾值；`entity` 与改造前逐条一致；`to_output_dict` 字段集合与改造前一致；摘要 ≤200 字且未出现幻觉事实（抽查记忆文本）；`consistency_log.jsonl` 记录完整决策链（含 domain/field 通用结构）；`performance.log` 对比延迟增幅（预期 +30%~60%，用户已接受）；消融对比确认摘要带来的修正全部有本片原文支撑；**配置表驱动的守卫对多字段生效而非仅孕周**（用血压/体重的真实 badcase 抽查）。

## 风险与兜底

1. **摘要幻觉/漂移**：摘要模型可能编造事实并在滚动中放大。缓解：摘要 prompt 约束"仅从片段提取"；200 字上限强制压缩；摘要绝不写进 entity/postStruct（只影响抽取输入）；下游有通用一致性守卫兜底；消融验证中人工抽查记忆文本。残余风险：摘要幻觉诱导抽取幻觉——由 `dedup_extracted_tags`（`(key,term,value)` 去重）与守卫层共同兜底，可随时 `--disable-summary` 回退。
2. **延迟**：每片段 +1 次 max_tokens=256 的小调用（预填 ~500 token + 短 decode），预计单会话 +30%~60%，用户已接受；性能日志单独统计摘要耗时。
3. **anchoring**：注入块内【使用约束】+ system prompt 规则双重反锚定；首片无摘要与现状完全一致。
4. **摘要调用失败**：沿用旧摘要继续，不中断抽取，留痕 consistency_log。
5. **通用路由/守卫误伤**：历史标记词误命中（如"上次产检30周"属本次妊娠）→ 路由到 otherNote 不覆盖当前值——对当前状态字段是正确的保守行为；误伤率高时收紧 `TEMPORAL_MARKERS.historical`（配置即修复）。范围守卫误拒真实值 → `SCALAR_GUARD_RULES` 调整配置行。
6. **裸数字冲突**（无上下文语义）仍可能 last-wins——但配置了 cross 守卫的字段在日期证据存在时能正确裁决，**兜底行为不差于现状**；这是 ASR/表达本身的信息缺失，非管线可解。
7. **跨片段回写**：每文件自含、写盘即终值，下游 Java 逐文件读取逻辑零变化。
8. **分组边界**：同患者多次就诊按日期拆组；`专科检查.json` 无前缀单独成组（其 meta.sourceFile 指向 437427，默认不并入状态链，可后续按 meta 兜底）。
9. **非数字孕周**（`30-32周`、中文数字碎片）由守卫的 range/cross 维度拒写或维持现状；ASR 侧残余问题后续单独处理。
10. **离线回放**：`stage2_4_after_llm.py` jsonl 回放无 LLM 可调，只享受通用路由+守卫；滚动摘要相关行为仅在线路径可用。

## 关键文件

| 文件 | 改动 |
|---|---|
| `prompt/summarize_context.txt`（新增） | 滚动语义摘要维护 prompt（纯文本输出） |
| `prompt/user_prompt.txt` | 加 `{summary}` 占位 |
| `prompt/extract_prompt_up_0911_role.txt` | `:91` 后插 1 条通用"当前状态 vs 历史提及"规则 |
| `code/session_aggregation.py`（新增） | 元数据补全/分组排序/通用编排回写（零字段知识） |
| `code/llm_extractor.py` | `extract(..., summary_text=None)`、`_render_summary_block`、`update_summary` |
| `code/mapping.py` | `resolve_field_target`/`is_historical_mention` + 标签循环 `:899` 后一条通用历史路由 + 类型转换小函数抽取复用 |
| `code/mapping_dicts.py` | `TEMPORAL_MARKERS`、`CURRENT_STATE_FIELDS`、`SCALAR_GUARD_RULES` 配置表 |
| `code/stage2_4_after_llm.py` | `_overwrite_guard` + `CROSS_CHECKERS`（无字段名分支）+ 写标量前统一调用 |
| `code/main_struct.py` | `process_fragment` 拆分、滚动摘要维护、CLI 开关、`session_aggregation` 接入点 |
| `tests/`（新增 3 个文件 + 更新 2 个） | 见各阶段测试小节 |
