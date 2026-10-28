"""通用一致性守卫层回归测试（T2）。

覆盖：
- 历史提及路由（跨字段参数化，非孕周专属）
- 当前标记不路由；日期字段弱标记豁免（"上次月经"即末次月经）
- 三态字段边界（既往史是历史域，不路由，否认不丢失）
- 覆盖守卫（孕周日期一致性 / 数值范围 / 未配置与证据不足保持 last-wins）
- 一致性日志通用结构

运行：pytest tests/test_consistency_layer.py -v
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

import consistency  # noqa: E402
from mapping import is_historical_mention, resolve_field_target, route_and_transform  # noqa: E402
from stage2_4_after_llm import PostStructureStage24  # noqa: E402


def _patch(tags, dov=None):
    return route_and_transform(tags, dov)


def _run(tags, dov="2026-08-12"):
    engine = PostStructureStage24()
    engine.init_session("s", dov)
    engine.process_session("s", tags)
    return engine.state_buffer["s"]


# ---------------- 历史提及路由 ----------------

@pytest.mark.parametrize("key, term, value, domain, field, note_domain, label", [
    ("孕周", "患者上次妊娠30周", "30周", "root", "gwov", "hpi", "孕周"),
    ("收缩压", "上次量血压120", "120", "physicalExamination", "systolic", "physicalExamination", "收缩压"),
    ("体重", "之前体重67kg", "67kg", "physicalExamination", "weight", "physicalExamination", "体重"),
    ("宫高", "上次宫高28cm", "28cm", "gynecologicalExamination", "fundalHeight",
     "gynecologicalExamination", "宫高"),
])
def test_historical_mention_routes_to_other_note(key, term, value, domain, field, note_domain, label):
    patch = _patch([{"key": key, "term": term, "value": value, "raw": term}])
    assert not patch[domain].get(field), "历史提及不得写入当前状态字段"
    note = patch[note_domain].get("otherNote")
    assert note and f"历史提及[{label}]" in note


@pytest.mark.parametrize("key, term, value, domain, field, expected", [
    ("孕周", "患者现在32周", "32周", "root", "gwov", "32+0"),
    ("收缩压", "这次血压120", "120", "physicalExamination", "systolic", 120),
    ("体重", "目前体重67kg", "67kg", "physicalExamination", "weight", 67.0),
])
def test_current_marker_not_routed(key, term, value, domain, field, expected):
    patch = _patch([{"key": key, "term": term, "value": value, "raw": term}])
    assert patch[domain][field] == expected
    assert not patch["hpi"].get("otherNote")


def test_last_menstrual_weak_marker_exempt():
    """"上次月经"即末次月经，日期字段不受弱标记影响。"""
    patch = _patch([{"key": "末次月经", "term": "上次月经是2月9号",
                     "value": "2月9号", "raw": "上次月经是2月9号"}])
    assert patch["hpi"].get("lmp")
    assert not patch["hpi"].get("otherNote")


def test_status_field_not_routed_keeps_denial():
    """既往史/家族史本身就是历史域：带"既往"的否认必须保留在三态字段。"""
    patch = _patch([{"key": "高血压", "term": "患者否认既往高血压病史",
                     "value": "否认", "raw": "都没有"}])
    sd = patch["pmh"].get("hypertension")
    assert sd is not None and sd.status == 0
    assert not patch["pmh"].get("otherNote")


@pytest.mark.parametrize("text, allow_weak, expected", [
    ("患者现在32周", True, False),
    ("患者既往妊娠30周时", True, True),
    ("上次量血压120", True, True),
    ("上次量血压120", False, False),
    ("上次月经是2月9号", False, False),
    ("患者目前血压120，以前高过", True, False),
    ("", True, False),
])
def test_is_historical_mention(text, allow_weak, expected):
    assert is_historical_mention(text, allow_weak=allow_weak) is expected


def test_resolve_field_target_generic():
    assert resolve_field_target("孕周") == ("root", "gwov")
    assert resolve_field_target("收缩压") == ("physicalExamination", "systolic")
    assert resolve_field_target("宫高") == ("gynecologicalExamination", "fundalHeight")
    assert resolve_field_target("不存在的键") is None


# ---------------- 覆盖守卫 ----------------

def test_gwov_guard_uses_date_consistency():
    engine = PostStructureStage24()
    engine.init_session("s", "2026-08-12")
    engine.process_session("s", [
        {"key": "末次月经", "term": "末次月经2026-01-20", "value": "2026-01-20", "raw": "x"},
        {"key": "孕周", "term": "患者本次妊娠孕周", "value": "30周", "raw": "现在30周"},
    ])
    state = engine.state_buffer["s"]
    assert state.gwov == "30+0"

    # 与 LMP 推算（29+1）相差 48 天 → 保留旧值
    engine.process_session("s", [{"key": "孕周", "term": "患者本次妊娠孕周",
                                 "value": "36周", "raw": "现在36周"}])
    assert state.gwov == "30+0"

    # 与推算一致（29+0）→ 允许覆盖
    engine.process_session("s", [{"key": "孕周", "term": "患者本次妊娠孕周",
                                 "value": "29周", "raw": "现在29周"}])
    assert state.gwov == "29+0"


def test_gwov_guard_rejects_non_numeric_over_numeric():
    state = _run([
        {"key": "孕周", "term": "患者本次妊娠孕周", "value": "30周", "raw": "现在30周"},
        {"key": "孕周", "term": "患者本次妊娠孕周", "value": "30-32周", "raw": "30到32周"},
    ])
    assert state.gwov == "30+0"


def test_gwov_guard_without_date_evidence_keeps_last_wins():
    """无日期证据 → 维持现状后片覆盖（兜底不差于改造前）。"""
    engine = PostStructureStage24()
    engine.init_session("s", None)
    engine.process_session("s", [{"key": "孕周", "term": "患者本次妊娠孕周",
                                 "value": "30周", "raw": "现在30周"}])
    engine.process_session("s", [{"key": "孕周", "term": "患者本次妊娠孕周",
                                 "value": "36周", "raw": "现在36周"}])
    assert engine.state_buffer["s"].gwov == "36+0"


def test_range_guard_rejects_outlier():
    engine = PostStructureStage24()
    engine.init_session("s", None)
    engine.process_session("s", [{"key": "体重", "term": "患者体重60kg",
                                 "value": "60kg", "raw": "x"}])
    engine.process_session("s", [{"key": "体重", "term": "患者体重18kg",
                                 "value": "18kg", "raw": "x"}])
    assert engine.state_buffer["s"].physicalExamination.weight == 60.0


def test_unconfigured_field_keeps_last_wins():
    engine = PostStructureStage24()
    engine.init_session("s", None)
    engine.process_session("s", [{"key": "脉搏", "term": "患者脉搏80次/分",
                                 "value": "80", "raw": "x"}])
    engine.process_session("s", [{"key": "脉搏", "term": "患者脉搏90次/分",
                                 "value": "90", "raw": "x"}])
    assert engine.state_buffer["s"].physicalExamination.pulse == 90


# ---------------- 审计日志 ----------------

def test_consistency_log_generic_structure():
    consistency.drain()
    _patch([{"key": "孕周", "term": "患者上次妊娠30周", "value": "30周", "raw": "上次30周"}])
    events = consistency.drain()
    assert events, "历史提及路由应有日志"
    first = events[0]
    assert first["category"] == "history_route"
    assert first["domain"] == "root" and first["field"] == "gwov"
    assert first["label"] == "孕周"
    json.dumps(first, ensure_ascii=False)


def test_guard_event_recorded():
    """跨 patch 才走状态机守卫（同 patch 内由 mapping 片内保护处理）。"""
    consistency.drain()
    engine = PostStructureStage24()
    engine.init_session("s", None)
    engine.process_session("s", [{"key": "孕周", "term": "患者本次妊娠孕周",
                                 "value": "30周", "raw": "现在30周"}])
    engine.process_session("s", [{"key": "孕周", "term": "患者本次妊娠孕周",
                                 "value": "30-32周", "raw": "30到32周"}])
    events = consistency.drain()
    guard_events = [e for e in events if e.get("category") == "overwrite_guard"]
    assert guard_events and guard_events[0]["domain"] == "root"
    assert guard_events[0]["field"] == "gwov"


def test_write_jsonl(tmp_path):
    consistency.drain()
    consistency.record(category="summary", decision="keep_old", reason="error: x")
    path = consistency.write_jsonl(tmp_path / "consistency_log.jsonl")
    assert path is not None and path.exists()
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["category"] == "summary"
