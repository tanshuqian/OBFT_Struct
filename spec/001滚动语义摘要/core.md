# Core：切片 + 动态语义摘要 核心设计

> 一句话：把 LLM 的长距离语义理解放到**每个切片的抽取当下**（滚动语义摘要注入），
> 规则层退化为**配置驱动的通用确定性守卫**（所有字段同一代码路径），
> 跨片段一致性交给**零字段知识的通用会话聚合**；下游契约与消费方式全程不动。

---

## 1. 核心思路与模块边界

### 1.1 核心思路

问题本质：每个切片的 LLM 看不到前文，跨切片合并只能靠"后片覆盖"等顺序规则硬扛，长距离语义（前后孕周不一致、跨片指代、历史提及 vs 当前状态）无法在语义层解决。

三个层次，各司其职：

| 层次 | 机制 | 作用 |
|---|---|---|
| **语义层（LLM，主）** | 滚动语义摘要 S 随切片向前传递，注入每次抽取 | 消歧发生在抽取当下：模型带着对前文的理解判断"现在32周"是当前、"上次30周"是历史、"那个"指什么 |
| **规则层（确定性，兜底）** | 通用历史提及路由 + 通用覆盖守卫，全部配置驱动 | 语义层漏网时（LLM 没标历史语义、裸数字矛盾）的确定性安全网；所有字段统一走同一代码路径 |
| **聚合层（基础设施，通用）** | 同患者跨片段共享 state 与摘要 | 8.21 报告"跨片段孕周不一致"的根治：片段间不再是独立 session |

### 1.2 模块边界

| 模块 | 文件 | 职责 | 明确不管 |
|---|---|---|---|
| LLM 调用封装 | `code/llm_extractor.py` | `extract`（带摘要注入）/ `update_summary`（摘要刷新）；模板渲染；JSON 解析与去重 | 医疗字段、路由规则、切片编排 |
| 摘要规则 | `prompt/summarize_context.txt` | 语义记忆维护的 prompt 规则 | 抽取四字段格式 |
| 抽取规则 | `prompt/extract_prompt_up_0911_role.txt` + `user_prompt.txt` | 四字段抽取规则 + 摘要占位 | 切片、状态机、守卫 |
| 编排引擎 | `code/main_struct.py` | 切片、逐片编排、state 缓冲、滚动摘要容器、一致性日志、CLI | 字段语义、历史判定 |
| 路由 + 配置 | `code/mapping.py` + `code/mapping_dicts.py` | tag→字段路由、通用历史提及路由、三张配置表 | 会话聚合、LLM |
| 状态机 + 守卫 | `code/stage2_4_after_llm.py` | 合并语义（阳性优先/追加/覆盖）、`_overwrite_guard` | LLM、摘要、分组 |
| 会话聚合 | `code/session_aggregation.py`（新增） | 元数据补全、分组排序、通用编排与回写 | **医疗字段（零字段知识）** |
| 输出契约 | `code/schemas.py` | Java 契约 | 不改 |

**边界约定**：
- 摘要绝不进入 entity/postStruct——只影响抽取输入，幻觉影响有界；
- 配置表是规则层唯一的"字段知识"来源——代码中无字段名分支，新增字段 = 加配置行；
- `session_aggregation.py` 只依赖 engine 三原语（`init_session`/`process_fragment`/`_finalize_session_state`），不含任何医疗字段字面量。

---

## 2. 调用链（把模块串起来）

### 2.1 单会话逐切片调用链

```
main() ── parse_input_file ──> sessions
   │
   ▼
MainStructEngine.init_session(sid, dov)          # 创建 state + 重置滚动摘要 S=""
   │
   ▼
process_raw_session(sid, full_text)              # 签名/返回值不变（向后兼容）
 ├─ split_into_chunks(text)                      # 4行/重叠1行，不变
 └─ process_fragment(sid, full_text)
     for chunk in chunks:
       S = rolling_summary[sid]                              ──┐
       tags, t1 = llm.extract(chunk, summary_text=S)  # LLMExtractor │ 语义层
       route_and_transform(tags, state.dov)           # mapping   │ 规则层
           └─ 通用历史提及路由（配置表命中→域otherNote，continue）
       _apply_patch(state, patch)                     # stage2_4 │
           └─ _overwrite_guard(state, domain, field, incoming)
       S' = llm.update_summary(S, chunk)              # LLMExtractor │ 语义层
       rolling_summary[sid] = S'                               ──┘
 ├─ _finalize_session_state(state)                  # 主诉兜底
 └─ return (llm_time, all_tags)                     # all_tags = dedup(所有切片 tags)
```

### 2.2 跨片段分组调用链

```
main() ── parse_input_file(JSON目录) ──> sessions
   │
   ▼
enrich_session_metadata(sessions)          # session_aggregation：补 patient_id/visit_date/part/seg
   │
   ▼
group_sessions_by_patient(sessions)        # session_aggregation：[(group_key, [frag...])]
   │
   ▼
run_grouped_sessions(engine, sessions)
 └─ for group_key, frags:                          # 无任何医疗字段知识
      engine.init_session(group_key, dov)
      for i, frag in enumerate(frags):
        tags, t = engine.process_fragment(group_key, frag["text"],
                                          source_file=..., fragment_index=i)
        snapshot = engine.state_buffer[group_key].model_copy(
            deep=True, update={"sessionId": frag["session_id"]}).to_output_dict()
        回写 frag["source_file"]: entity=dedup(tags), postStruct=snapshot   # 写盘即终值
      engine._finalize_session_state(engine.state_buffer[group_key])
      回写最后片段: snapshot = 组最终状态
```

---

## 3. 分模块展开：规则与代码

### 3.1 摘要维护（`prompt/summarize_context.txt` + `LLMExtractor.update_summary`）

**规则**（prompt 核心约束）：语义记忆维护器；输出**纯文本**（禁 JSON）≤200 字；必含已确认事实（保留数值）、悬而未决指代、事件时间顺序；丢弃寒暄/已解决细节/无关闲聊；旧记忆为空则仅从新片段生成。

**代码**：

```python
# code/llm_extractor.py
SUMMARY_MAX_TOKENS = int(os.getenv("LLM_SUMMARY_MAX_TOKENS", "256"))

def update_summary(self, old_summary: str, fragment_text: str) -> tuple[str, float]:
    # messages = [system=摘要prompt全文, user=模板渲染 {summary}/{chunk_text}]
    # temperature=0.0, max_tokens=SUMMARY_MAX_TOKENS, stop_token_ids=[151645]
    # 异常 → return (old_summary, elapsed) 并留痕；摘要失败不中断抽取
```

### 3.2 注入与抽取（`user_prompt.txt` + `LLMExtractor.extract` + system prompt 1 条规则）

**模板**：`user_prompt.txt` = `{summary}\n{chunk_text}`。

**渲染**（`_render_summary_block`）：摘要非空时块为
`## 前文对话语义记忆（仅供消歧，不是本片事实来源）` + 摘要 + `【使用约束】…不要重复输出…不得因其放弃提取本片明确陈述的事实。` + `## 本片对话`；
摘要为空时渲染结果与旧模板**逐字符一致**。单遍正则替换防二次替换。

**system prompt 新增 1 条**（`extract_prompt_up_0911_role.txt:91` 后）："当前状态 vs 历史提及"——状态型/单值字段仅记录本次就诊当前状态；历史信息 term 必须标历史语义；语义记忆只是背景。全字段通用表述，不点名孕周。

### 3.3 通用历史提及路由（`mapping.py` + 配置表）

**配置**（`mapping_dicts.py`）：`TEMPORAL_MARKERS`（historical/current 词表）、`CURRENT_STATE_FIELDS`（scalar+status 全字段，含 kind/label）。

**代码**（标签循环 `mapping.py:899` 归一化后、特殊规则与 `SCHEMA_MAP` 前，**一条**规则）：

```python
target = resolve_field_target(key)          # 复用 SCHEMA_MAP_EXPANDED
if target and target in CURRENT_STATE_FIELDS and is_historical_mention(
        f"{term_text} {val} {raw_text}"):
    note = str(term_text or val or raw_text).strip()
    if val and str(val) not in note:
        note = f"{note}（{val}）"
    patch_data[target[0]]["otherNote"] = _append_text(
        patch_data[target[0]].get("otherNote"),
        f"历史提及[{CURRENT_STATE_FIELDS[target]['label']}]：{note}")
    continue
```

`is_historical_mention`：含 current 标记 → False（当前优先）；含 historical 标记 → True。

### 3.4 通用覆盖守卫（`stage2_4_after_llm.py` + 配置表）

**配置**（`mapping_dicts.py`）：`SCALAR_GUARD_RULES = {(domain,field): {"range": (lo,hi)} 或 {"cross": "checker名", ...}}`。

**代码**（`_apply_patch` 写标量前统一调用，无字段名分支）：

```python
def _overwrite_guard(state, domain, field, incoming) -> str | None:
    existing = getattr(state, field) if domain == "root" else getattr(getattr(state, domain), field)
    if existing is None or incoming is None or existing == incoming:
        return None                              # 无冲突 → 放行
    rule = SCALAR_GUARD_RULES.get((domain, field))
    if not rule:
        return None                              # 未配置 → 现状 last-wins
    if "range" in rule and not (rule["range"][0] <= _to_number(incoming) <= rule["range"][1]):
        _log_guard(..., "range_reject"); return existing
    if "cross" in rule:
        checker = CROSS_CHECKERS[rule["cross"]]
        if not checker(state, incoming, rule) and checker(state, existing, rule):
            _log_guard(..., "cross_consistency"); return existing
    return None                                  # 证据不足 → last-wins
```

`CROSS_CHECKERS`：`ga_vs_dates`（孕周 vs LMP/EDD 推算 ±tolerance 天）、`before_dov`、`after_lmp_within_term` —— 通用 checker 按名注册，新维度=注册新 checker。

### 3.5 会话聚合（`session_aggregation.py`）

三个纯通用函数（见调用链 2.2）：`enrich_session_metadata`（文件名正则+meta 补元数据）、`group_sessions_by_patient`（患者聚合/多日期拆组/无前缀单独成组/组内 `(part, seg_start, session_id)` 排序）、`run_grouped_sessions`（编排+快照回写）。模块内无任何医疗字段字面量。

---

## 4. 数据流 / 状态流（更新顺序）

### 4.1 单切片内的更新顺序（关键约定）

```
输入 chunk
  │
  ├─ ① 读 S_{n-1}（滚动摘要）
  ├─ ② extract → tags          ← 受 S_{n-1} 影响（消歧在此发生）
  ├─ ③ patch = route_and_transform(tags)   ← 历史提及在此被路由走（tags → 域 otherNote）
  ├─ ④ state = _apply_patch(state, patch)  ← 覆盖守卫在此裁决（任何字段覆盖都过同一道门）
  ├─ ⑤ S_n = update_summary(S_{n-1}, chunk)  ← 摘要最后刷新
  └─ ⑥ 回写快照（分组模式：处理完该片段即回写该文件）
```

**顺序约定**：
- **摘要后刷新**：本片记忆不进入本片抽取（⑤ 在 ② 之后），只影响下一片——无自证循环；
- **摘要基于原文**：`update_summary` 输入是 chunk 原文，不是 tags——记忆质量不依赖抽取正确性；
- **守卫先于写入**：④ 是任何字段覆盖的唯一入口，规则层兜底在状态落定前生效；
- **写盘即终值**：⑥ 之后该文件不再被改写。

### 4.2 跨片段状态流转（S 与 state 同节奏前进）

```
frag1: state={}      S=""       → extract → state₁ → S₁ → 回写文件1（postStruct=state₁）
frag2: state=state₁  S=S₁       → extract → state₂ → S₂ → 回写文件2（postStruct=state₂）
  ……
fragN: state=state_{N-1}  S=S_{N-1} → extract → state_N → S_N → 回写文件N（=组最终状态）
```

- state 与摘要同节奏前进，互不等待；
- 每个文件回写**自己时点**的快照（增量），最后一个片段自然承载组最终状态；
- dov 推断只在 `state.dov is None` 时发生，随 state 跨片段流转。

---

## 5. 成功 / 失败对照（边界）

### 5.1 成功路径（语义层 + 规则层协同）

| 场景 | 语义层（带 S 抽取） | 规则层 | 结果 |
|---|---|---|---|
| 前片 30 周，后片"现在32周" | term=患者本次妊娠孕周 | 当前标记不路由；守卫放行（或日期证据支持） | gwov → 32+0 ✅ |
| 前片 30 周，后片"上次检查30周" | term 标历史语义 | 通用历史路由 → hpi.otherNote | gwov 保持 30+0 ✅ |
| 片 2 "那个也是" | S 携带指代（腹痛）→ 接续抽取 | — | 主诉正确补全 ✅ |
| "以前有高血压，这次量正常" | 历史语义 term / 当前值分开 | 历史提及路由 → pmh.otherNote | pmh.hypertension 不被历史值污染 ✅ |
| 裸数字冲突但有日期证据（30+0 vs 32+0，EDD 支持 30） | LLM 两者都当当前值 | 覆盖守卫 cross=ga_vs_dates 裁决 | gwov 保持 30+0 ✅ |

### 5.2 失败路径与兜底（每层失败都有下一层接住）

| 失败 | 检测 | 兜底 | 后果（与现状对比） |
|---|---|---|---|
| 摘要调用异常 | try/except | 沿用旧摘要继续，留痕日志 | 仅丢增量记忆，抽取不中断 |
| 摘要幻觉/漂移 | 抽查/A-B 验证 | 守卫层拦截覆盖；`--disable-summary` 可整体回退 | 可能诱导抽取，dedup+守卫兜底 |
| LLM 未标历史语义（漏网） | 状态机 | 覆盖守卫按日期证据裁决 | 有证据则纠正；无证据 last-wins |
| 裸数字矛盾且无日期证据 | — | 无证据 → last-wins | **与现状相同**（信息缺失，非管线可解） |
| 守卫误拒真实值 | 一致性日志 | 调 `SCALAR_GUARD_RULES` 配置行 | 保守行为：历史提及不覆盖当前值（方向安全） |
| 非数字孕周 `30-32周` | 守卫 range/cross | 拒写/维持现状 | 同现状，ASR 侧后续治理 |
| 摘要超长 | prompt 约束 | 200 字上限强制压缩 | 记忆压缩损失细节，可用 `LLM_SUMMARY_MAX_TOKENS` 调整 |

### 5.3 边界（可解 vs 不可解）

- **可解**：有上下文证据的消歧——时间标记词（现在/上次）、日期互证（LMP/EDD）、指代载体在记忆中的跨片接续。语义层为主、规则层兜底。
- **不可解**（信息缺失）：无任何标记的裸矛盾数字，语义层与规则层都无证据 → 退化为 last-wins（= 现状行为，不更差）。根治在 ASR 层，不在本管线。

---

## 6. 配置与总结（收口）

### 6.1 配置总表

| 类别 | 项 | 位置 |
|---|---|---|
| 环境变量 | `LLM_SUMMARY_PROMPT_FILE` / `LLM_SUMMARY_MAX_TOKENS`（默认 256） | 摘要 prompt 与输出上限 |
| 环境变量 | `LLM_SYS_PROMPT_FILE`（默认 0911_role）/ `VLLM_*` | 既有，不动 |
| CLI | `--group-by-patient`（默认关）/ `--disable-summary` | `main_struct.py` 新增开关 |
| 配置表 | `TEMPORAL_MARKERS` | 历史/当前时间标记词 |
| 配置表 | `CURRENT_STATE_FIELDS`（scalar+status，kind+label） | 历史提及路由目标集合 |
| 配置表 | `SCALAR_GUARD_RULES`（range/cross） | 覆盖守卫规则 |
| sidecar | `output_dir/consistency_log.jsonl` | 决策审计链（不进下游） |

**改数据不改代码**：新增字段守卫 = 配置表加一行；收紧/放宽标记词 = 改词表；新一致性维度 = 注册一个 checker。

### 6.2 总结（设计原则收口）

1. **语义问题交给语义层**：消歧发生在每个切片的抽取当下（滚动摘要注入），不做事后裁决；
2. **确定性兜底交给通用守卫**：一套路由 + 一个守卫函数 + 一张配置表，全字段统一，杜绝逐字段 badcase 补丁与高耦合；
3. **跨片段一致性交给通用聚合**：分组/排序/快照/回写零字段知识，只依赖 engine 原语；
4. **下游全程不动**：schema 不变、entity 原样、写盘即终值、每文件自含；一切兜底行为不差于现状，任何改动可开关回退。
