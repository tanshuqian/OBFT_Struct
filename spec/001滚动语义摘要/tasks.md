# Tasks：切片+动态语义摘要 实施任务

## 约定

- 依赖关系按阶段顺序：阶段 1 → 阶段 2 → 阶段 3 → 验证。每阶段末尾有**全量回归门禁**，门禁不过不进下一阶段。
- 验收口径：`python -m pytest tests/ -q` 全绿（113 现有 + 新增用例，含 skip/deselect 口径）。
- 任务粒度：每任务可独立 commit；涉及同一文件的连续任务按顺序做。
- 基线：开工前先跑一次全量测试，确认 113 用例基线全绿。

## 阶段 0：基线

| ID | 任务 | 验收 |
|---|---|---|
| T0.1 | `python -m pytest tests/ -q` 确认 113 用例基线全绿 | 全绿，无 error |

## 阶段 1：滚动语义摘要

| ID | 任务 | 涉及文件 | 验收 |
|---|---|---|---|
| T1.1 | 新建摘要维护 prompt（含 {summary}/{chunk_text} 占位、200 字上限、纯文本输出约束） | `prompt/summarize_context.txt`（新增） | 模板可被 `update_summary` 加载渲染 |
| T1.2 | `LLMExtractor` 增加 `update_summary(old_summary, fragment_text)`（max_tokens=256、异常返回旧摘要+日志）与 `_render_summary_block`、单遍正则替换；`extract` 加 keyword-only `summary_text=None` | `code/llm_extractor.py` | 摘要为空时渲染与旧模板逐字符一致；`extract` 旧签名调用不报错 |
| T1.3 | `user_prompt.txt` 改为 `{summary}\n{chunk_text}`；`extract_prompt_up_0911_role.txt:91` 后插入 1 条通用"当前状态 vs 历史提及"规则 | `prompt/user_prompt.txt`、`prompt/extract_prompt_up_0911_role.txt` | 只改这两处，无其他 prompt 变更 |
| T1.4 | `main_struct.py` 拆出 `process_fragment`/`_finalize_session_state`；`init_session` 重置滚动摘要；每切片后调 `update_summary` 并计耗时；`process_raw_session` 保持原签名 | `code/main_struct.py` | 旧调用方（llm_layer_test、main 流程）行为不变 |
| T1.5 | 新增 `tests/test_rolling_summary.py`（6 用例）；更新 `test_overlap_chunking.py` stub 签名与 `test_pipeline_offline_e2e.py` 假 LLM 剥离摘要块 | `tests/test_rolling_summary.py`（新增）、`tests/test_overlap_chunking.py`、`tests/test_pipeline_offline_e2e.py` | 阶段 1 门禁：`python -m pytest tests/ -q` 全绿 |
| T1.6 | 阶段 1 门禁：全量回归 | — | 113 + 新增全绿 |

## 阶段 2：通用一致性守卫层

| ID | 任务 | 涉及文件 | 验收 |
|---|---|---|---|
| T2.1 | 增加三张配置表：`TEMPORAL_MARKERS`、`CURRENT_STATE_FIELDS`（scalar+status 全字段）、`SCALAR_GUARD_RULES` | `code/mapping_dicts.py` | 纯数据；孕周/血压/三态均在列 |
| T2.2 | 增加 `resolve_field_target`/`is_historical_mention`；标签循环 `:899` 归一化后、特殊规则前插入**一条**通用历史提及路由；抽取日期/数值归一为可复用小函数 | `code/mapping.py` | 路由逻辑无字段名分支（断言可用 ast 抽查） |
| T2.3 | 增加 `_overwrite_guard` + `CROSS_CHECKERS`（ga_vs_dates/before_dov/after_lmp_within_term/range）；root 循环 `:188-192` 与 domain setattr 前统一调用 | `code/stage2_4_after_llm.py` | 守卫无字段名分支；无配置/证据不足时返回 None（last-wins） |
| T2.4 | 一致性日志 `output_dir/consistency_log.jsonl`（通用 `{domain, field, ...}` 结构，记录路由/守卫/摘要失败） | `code/main_struct.py` 或独立小函数 | 日志不进入 entity/postStruct |
| T2.5 | 新增 `tests/test_consistency_layer.py`（跨字段参数化：历史路由/当前标记/守卫/日志/回归） | `tests/test_consistency_layer.py`（新增） | 阶段 2 门禁：全量回归全绿 |
| T2.6 | 阶段 2 门禁：全量回归（重点看既有孕周/血压相关用例无破坏） | — | 全绿 |

## 阶段 3：通用会话聚合

| ID | 任务 | 涉及文件 | 验收 |
|---|---|---|---|
| T3.1 | 新建 `session_aggregation.py`：`enrich_session_metadata` / `group_sessions_by_patient` / `run_grouped_sessions`（只依赖 engine 三原语，零字段知识） | `code/session_aggregation.py`（新增） | ast 断言：模块源码无医疗字段字面量 |
| T3.2 | `_parse_json_directory` 调用 `enrich_session_metadata`；`main()` 加 `--group-by-patient`/`--disable-summary` CLI 开关与分组分支 | `code/main_struct.py` | 不传新参数行为与现状一致 |
| T3.3 | 新增 `tests/test_patient_grouping.py`（全 tmp_path：分组排序/流转/快照/写盘即终值/entity 原样） | `tests/test_patient_grouping.py`（新增） | 阶段 3 门禁：全量回归全绿 |
| T3.4 | 阶段 3 门禁：全量回归 | — | 全绿 |

## 验证

| ID | 任务 | 命令/方式 | 验收 |
|---|---|---|---|
| V1 | 真实数据副本运行 + 摘要消融 + 无分组基线 | 见 `plan.md` 验证节三条命令 | 3 患者组 postStruct 无矛盾值；entity 与改造前逐条一致 |
| V2 | 性能与审计 | 对比 `performance.log`（摘要耗时单独统计，预期 +30%~60%）；抽查 `consistency_log.jsonl` 决策链；抽查摘要文本无幻觉 | 延迟增幅在预期内；日志完整；A/B 差异均有本片原文支撑 |

## 完成定义（DoD）

- 全量 pytest 绿；真实数据三跑完成且验收项通过；`to_output_dict()` 字段集合与改造前一致；`entity` 逐条一致；无新增下游契约字段；新配置表驱动多字段生效（非仅孕周）。

---

## 实施状态（2026-10-27）

- T0–T3 全部完成，各阶段门禁全绿：`python -m pytest tests/ -q` → **156 passed, 2 skipped, 2 deselected**（基线 109）。
- 新增测试文件：`test_rolling_summary.py`（11）、`test_consistency_layer.py`（25）、`test_patient_grouping.py`（11）。
- 新增模块：`code/consistency.py`、`code/session_aggregation.py`、`prompt/summarize_context.txt`。

### 有意偏差（避免语义误伤，已在代码注释与测试中固化）

1. **三态字段不参与历史提及路由**：既往史/家族史本身就是历史域，路由会把“患者否认既往高血压病史”从 `pmh.hypertension` 挪到 otherNote、丢失否认事实。配置表保留 `kind="status"` 供未来扩展，路由仅作用于 `kind="scalar"`。
2. **日期字段豁免弱标记**：“上次月经/上次预产期”指的就是同一对象，`hpi.lmp/edd/sureEdd` 配置 `weak_markers=False`。
3. **分组模式派生 dov**：JSON 片段无显式就诊日期时，由文件名 `YYYYMMDD` 派生 `YYYY-MM-DD`，否则孕周守卫缺少日期证据。非分组模式行为不变。

### 真实数据离线回放（0812UnitTest 副本，用源文件既有 entity 作为回放输入）

- 25 片段 / 4 组（3 患者 + 专科检查）；每组共享 state 与滚动记忆。
- `entity` 无重复三元组（修复了分组回写未去重的问题，新增 `test_entity_dedup_across_chunks`）。
- `postStruct` 顶层 17 键与改造前一致，无 summary 泄漏。
- 434823 组的 LMP（5月19日）使守卫拒绝了后片 30+3，最终 `gwov=11+0`，与 LMP 推算 12+1 一致（1 条 overwrite_guard 审计）。

### 待办（需真实 vLLM 服务）

- V1 摘要开关 A/B：`--group-by-patient`、`--group-by-patient --disable-summary`、无分组基线三跑对比。
- V2 `performance.log` 延迟对比（预期 +30%~60%）；人工抽查摘要文本无幻觉。
- 8.21 三位患者最终 `gwov` 人工复核；`consistency_log.jsonl` 决策链抽查。
