"""通用会话聚合回归测试（T3）。

覆盖：
- 元数据补全与分组排序（part / segment_start / 无前缀文件 / 多次就诊拆组）
- 组内 state、dov、滚动摘要跨片段流转
- 增量快照：每文件 = 处理到该片段时的状态；最后片段 = 组最终状态
- entity 原样回写、源文件其余字段保留
- 模块零医疗字段知识（ast 断言）

运行：pytest tests/test_patient_grouping.py -v
"""
import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

from main_struct import MainStructEngine, parse_input_file  # noqa: E402
from session_aggregation import (  # noqa: E402
    enrich_session_metadata,
    group_sessions_by_patient,
    run_grouped_sessions,
)

CODE_DIR = Path(__file__).resolve().parents[1] / "code"


def _sessions(names):
    return [{"session_id": n, "text": "聊天内容足够长", "source_file": Path(n)} for n in names]


def _write_json(dirpath: Path, name: str, text: str, start=None) -> Path:
    payload = {
        "txt": text,
        "entity": [],
        "postStruct": {},
        "meta": {"fileName": f"{name}.wav"},
    }
    if start is not None:
        payload["meta"]["segmentStart"] = start
    path = dirpath / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


# ---------------- 元数据与分组 ----------------

def test_metadata_enrichment():
    session = enrich_session_metadata([{
        "session_id": "434823_20260812_150914581_part11_seg_107-172",
        "text": "x",
    }])[0]
    assert session["patient_id"] == "434823"
    assert session["visit_date"] == "20260812"
    assert session["part_index"] == 11
    assert session["segment_start"] == 107.0


def test_group_and_sort_order():
    sessions = enrich_session_metadata(_sessions([
        "434823_20260812_150914581_part11_seg_107-172",
        "434823_20260812_150914581_part04_clip_128-182",
        "434823_20260812_150914581_part04_clip_60-128",
        "专科检查",
    ]))
    groups = dict(group_sessions_by_patient(sessions))
    assert set(groups) == {"434823", "file:专科检查"}
    frags = groups["434823"]
    assert [f["session_id"] for f in frags] == [
        "434823_20260812_150914581_part04_clip_60-128",
        "434823_20260812_150914581_part04_clip_128-182",
        "434823_20260812_150914581_part11_seg_107-172",
    ]


def test_multiple_visit_dates_split():
    sessions = enrich_session_metadata(_sessions([
        "111_20260812_090000_part01_seg_0-10",
        "111_20260901_090000_part01_seg_0-10",
    ]))
    keys = [k for k, _ in group_sessions_by_patient(sessions)]
    assert keys == ["111#20260812", "111#20260901"]


def test_meta_segment_start_preferred_over_filename():
    sessions = [{
        "session_id": "222_20260812_090000_part03_seg_100-150",
        "text": "x",
        "segment_start": 99.5,
    }]
    enrich_session_metadata(sessions)
    assert sessions[0]["segment_start"] == 99.5


# ---------------- 分组编排 ----------------

class _GroupFakeLLM:
    """记录每片抽取收到的摘要；固定返回孕周 30周。"""

    def __init__(self):
        self.summaries = []

    def extract(self, chunk, return_raw=False, *, summary_text=None):
        self.summaries.append(summary_text)
        return [{"key": "孕周", "term": "患者本次妊娠孕周",
                 "value": "30周", "raw": "现在30周"}], 0.0

    def update_summary(self, old_summary, fragment_text):
        return f"{old_summary}记忆{len(self.summaries)}", 0.0


def _make_grouped_setup(tmp_path):
    _write_json(tmp_path, "333_20260812_090000_part01_seg_0-50", "第一段对话内容足够长")
    _write_json(tmp_path, "333_20260812_090000_part02_seg_50-100", "第二段对话内容足够长")
    sessions = parse_input_file(tmp_path)
    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm = _GroupFakeLLM()
    return sessions, engine


def test_grouped_run_state_and_summary_flow(tmp_path):
    sessions, engine = _make_grouped_setup(tmp_path)
    processed, _, group_count = run_grouped_sessions(engine, sessions, output_dir=tmp_path)
    assert (processed, group_count) == (2, 1)

    assert engine.llm.summaries[0] in (None, ""), "组内首片段不得带摘要"
    assert engine.llm.summaries[1], "第二片段应继承前片段生成的记忆"
    assert len(engine.state_buffer) == 1, "同患者片段必须共享一个 state"


def test_per_file_incremental_snapshot_and_last_final(tmp_path):
    sessions, engine = _make_grouped_setup(tmp_path)
    run_grouped_sessions(engine, sessions, output_dir=tmp_path)

    first = json.loads((tmp_path / "333_20260812_090000_part01_seg_0-50.json").read_text(encoding="utf-8"))
    last = json.loads((tmp_path / "333_20260812_090000_part02_seg_50-100.json").read_text(encoding="utf-8"))

    # 增量快照：第一片段尚未做组末兜底
    assert first["postStruct"]["hpi"]["chiefcomplaint"] is None
    assert last["postStruct"]["hpi"]["chiefcomplaint"] == "无不适，常规产检"
    # sessionId 各归各文件，不泄漏组 key
    assert first["postStruct"]["sessionId"] == "333_20260812_090000_part01_seg_0-50"
    assert last["postStruct"]["sessionId"] == "333_20260812_090000_part02_seg_50-100"
    # 两文件都写入当前 gwov；entity 为该片段自己的去重 tags
    assert first["postStruct"]["gwov"] == "30+0"
    assert last["postStruct"]["gwov"] == "30+0"
    assert len(first["entity"]) == 1 and len(last["entity"]) == 1


def test_writeback_preserves_source_fields(tmp_path):
    _write_json(tmp_path, "444_20260812_090000_part01_seg_0-50", "这段对话内容确实足够长")
    sessions = parse_input_file(tmp_path)
    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm = _GroupFakeLLM()
    run_grouped_sessions(engine, sessions, output_dir=tmp_path)

    data = json.loads((tmp_path / "444_20260812_090000_part01_seg_0-50.json").read_text(encoding="utf-8"))
    assert data["txt"] == "这段对话内容确实足够长"
    assert data["meta"]["fileName"] == "444_20260812_090000_part01_seg_0-50.wav"
    assert data["postStruct"]["sessionId"] == "444_20260812_090000_part01_seg_0-50"


def test_dov_derived_from_filename_date(tmp_path):
    """JSON 片段无显式 dov 时，由文件名就诊日期派生，供日期标准化与一致性校验使用。"""
    sessions, engine = _make_grouped_setup(tmp_path)
    run_grouped_sessions(engine, sessions, output_dir=tmp_path)
    assert engine.state_buffer["333"].dov == "2026-08-12"


def test_entity_dedup_across_chunks(tmp_path):
    """重叠切片重复提取的同一事实，回写 entity 时必须收敛为 1 条。"""
    _write_json(tmp_path, "555_20260812_090000_part01_seg_0-50",
                "\n".join(f"对话行{i}内容" for i in range(5)))  # 5 行 -> 2 个重叠切片
    sessions = parse_input_file(tmp_path)
    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm = _GroupFakeLLM()
    run_grouped_sessions(engine, sessions, output_dir=tmp_path)

    data = json.loads((tmp_path / "555_20260812_090000_part01_seg_0-50.json").read_text(encoding="utf-8"))
    assert len(engine.llm.summaries) == 2, "应产生两个重叠切片"
    assert len(data["entity"]) == 1, "跨切片重复应在回写前收敛"


def test_summary_disabled_in_grouped_mode(tmp_path):
    sessions, engine = _make_grouped_setup(tmp_path)
    engine.enable_summary = False
    run_grouped_sessions(engine, sessions, output_dir=tmp_path)
    assert engine.llm.summaries, "抽取调用仍应发生"
    assert all(s in (None, "") for s in engine.llm.summaries), "关闭摘要后不得注入任何记忆"


# ---------------- 通用性约束 ----------------

def test_aggregation_module_has_no_medical_field_literals():
    """session_aggregation 必须保持零医疗字段知识（通用基础设施）。"""
    source = (CODE_DIR / "session_aggregation.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    literals = {
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    forbidden = {
        "gwov", "hpi", "pmh", "obh", "fh", "fetusExam", "chiefcomplaint",
        "lmp", "edd", "sureEdd", "gravidity", "parity",
        "孕周", "高血压", "糖尿病", "末次月经", "预产期", "宫高", "腹围", "血压",
    }
    assert not (literals & forbidden), f"聚合模块出现医疗字段字面量: {literals & forbidden}"
