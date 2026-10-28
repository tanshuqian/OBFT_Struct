"""滚动语义摘要回归测试（T1）。

覆盖：
- 摘要注入的编排顺序（首片无摘要；每片抽取后紧跟一次摘要刷新；摘要只影响后续切片）
- user prompt 渲染（无摘要与旧模板逐字符一致；有摘要含记忆块与反 anchoring 约束）
- 摘要调用失败沿用旧摘要、不中断抽取
- 指代跨切片接续（片 2 的抽取能看到片 1 生成的记忆）

运行：pytest tests/test_rolling_summary.py -v
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

from llm_extractor import (  # noqa: E402
    LLMExtractor,
    SUMMARY_CHUNK_MARKER,
    SUMMARY_CONSTRAINT,
    SUMMARY_HEADER,
    _render_user_prompt,
)
from main_struct import MainStructEngine  # noqa: E402


def _text(n):
    return "\n".join(f"L{i}" for i in range(n))


def _resp(content: str):
    class M:
        pass

    class C:
        pass

    class R:
        pass

    M.content = content
    C.message = M()
    R.choices = [C()]
    return R()


# ---------------- 渲染层 ----------------

def test_empty_summary_render_matches_legacy():
    """摘要为空时渲染结果与旧模板（仅 {chunk_text}）逐字符一致。"""
    legacy = "{chunk_text}\n".replace("{chunk_text}", "D:你好")
    assert _render_user_prompt("{summary}\n{chunk_text}\n", "D:你好", None) == legacy
    assert _render_user_prompt("{summary}\n{chunk_text}\n", "D:你好", "") == legacy
    assert _render_user_prompt("{summary}\n{chunk_text}\n", "D:你好", "   ") == legacy


def test_summary_block_has_anti_anchoring_constraint():
    prompt = _render_user_prompt("{summary}\n{chunk_text}\n", "P:现在32周", "患者此前30周")
    assert SUMMARY_HEADER in prompt
    assert SUMMARY_CONSTRAINT in prompt
    assert SUMMARY_CHUNK_MARKER in prompt
    assert "患者此前30周" in prompt
    assert prompt.rstrip().endswith("P:现在32周")


def test_single_pass_replacement():
    """正文里恰好出现 {summary}/{chunk_text} 字面量时不被二次替换。"""
    prompt = _render_user_prompt("{summary}\n{chunk_text}\n", "正文 {summary} 结束", "记忆")
    assert prompt.count(SUMMARY_HEADER) == 1
    assert "正文 {summary} 结束" in prompt


def _make_extractor(create):
    llm = LLMExtractor(base_url="http://fake", model_name="fake")
    llm.client.chat.completions.create = create
    return llm


def test_extract_injects_summary_and_keeps_return_raw_tuple():
    captured = {}

    def create(**kwargs):
        captured["content"] = kwargs["messages"][1]["content"]
        return _resp('[{"key":"孕周","term":"患者本次妊娠孕周","value":"32周","raw":"现在32周"}]')

    llm = _make_extractor(create)
    parsed, elapsed, raw = llm.extract("P:现在32周", return_raw=True, summary_text="患者此前30周")
    assert len(parsed) == 1 and isinstance(elapsed, float) and raw
    assert SUMMARY_HEADER in captured["content"]
    assert "患者此前30周" in captured["content"]

    llm.extract("P:现在32周")
    assert SUMMARY_HEADER not in captured["content"], "无摘要时不应出现记忆块"


def test_update_summary_failure_keeps_old_summary():
    def create(**kwargs):
        raise RuntimeError("vLLM down")

    llm = _make_extractor(create)
    summary, elapsed = llm.update_summary("旧记忆", "P:现在32周")
    assert summary == "旧记忆"
    assert elapsed >= 0.0


def test_update_summary_success_trims_content():
    def create(**kwargs):
        assert kwargs["max_tokens"] == 256
        return _resp("  患者现在32周，胎监已开  \n")

    llm = _make_extractor(create)
    summary, elapsed = llm.update_summary("", "P:现在32周")
    assert summary == "患者现在32周，胎监已开"
    assert elapsed >= 0.0


# ---------------- 编排层 ----------------

class _RecordingLLM:
    """记录每次抽取/摘要调用的顺序与入参。"""

    def __init__(self):
        self.calls = []

    def extract(self, chunk, return_raw=False, *, summary_text=None):
        self.calls.append(("extract", chunk, summary_text))
        return [{"key": "孕周", "term": "患者本次妊娠孕周", "value": "30周", "raw": chunk[:20]}], 0.0

    def update_summary(self, old_summary, fragment_text):
        self.calls.append(("summary", old_summary, fragment_text))
        memory = f"{old_summary}+{fragment_text[:4]}"
        return memory, 0.0


def test_summary_order_per_chunk():
    """首片抽取无摘要；每片抽取后紧跟一次摘要刷新；摘要只影响后续切片。"""
    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm = _RecordingLLM()
    engine.init_session("s", None)
    engine.process_raw_session("s", _text(5))  # 5 行 -> 2 个重叠切片

    kinds = [c[0] for c in engine.llm.calls]
    assert kinds == ["extract", "summary", "extract", "summary"]

    first_extract, first_summary, second_extract = (
        engine.llm.calls[0], engine.llm.calls[1], engine.llm.calls[2])
    assert first_extract[2] == "", "首片不得带摘要"
    assert first_summary[1] == "" and first_summary[2].startswith("L0")
    expected = f"{first_summary[1]}+{first_summary[2][:4]}"
    assert second_extract[2] == expected, "第二片应带上首片生成的记忆（且仅带一次）"


def test_summary_disabled_passes_no_summary():
    engine = MainStructEngine(lines_per_chunk=4, enable_summary=False)
    engine.llm = _RecordingLLM()
    engine.init_session("s", None)
    engine.process_raw_session("s", _text(5))

    kinds = [c[0] for c in engine.llm.calls]
    assert kinds == ["extract", "extract"]
    assert all(c[2] in (None, "") for c in engine.llm.calls)


def test_reference_resolution_uses_memory():
    """指代场景：片 2 的抽取 prompt 携带片 1 记忆中的'腹痛'。"""
    memories = {
        "L0\nL1\nL2\nL3": "患者主诉阵发性腹痛",
    }

    class _RefLLM(_RecordingLLM):
        def update_summary(self, old_summary, fragment_text):
            self.calls.append(("summary", old_summary, fragment_text))
            return memories.get(fragment_text, old_summary), 0.0

    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm = _RefLLM()
    engine.init_session("s", None)
    engine.process_raw_session("s", "\n".join(["L0", "L1", "L2", "L3", "那个也是"]))

    second = engine.llm.calls[2]
    assert second[0] == "extract"
    assert "阵发性腹痛" in second[2], "第二片抽取应继承前片记忆中的指代对象"


def test_summary_time_counted():
    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm = _RecordingLLM()
    engine.init_session("s", None)
    total, _ = engine.process_raw_session("s", _text(5))
    assert engine.summary_llm_time == 0.0  # stub 返回 0 耗时
    assert total == 0.0


def test_rolling_summary_reset_on_new_session():
    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm = _RecordingLLM()
    engine.init_session("s1", None)
    engine.process_raw_session("s1", _text(4))
    assert engine._rolling_summary["s1"]

    engine.init_session("s2", None)
    assert engine._rolling_summary["s2"] == "", "init_session 必须重置滚动摘要"
    engine.process_raw_session("s2", "\n".join(["A0", "A1", "A2", "A3"]))
    first_extract = engine.llm.calls[-2]
    assert first_extract[2] == "", "新会话首片不得继承其他会话的记忆"
    json.dumps(engine.state_buffer["s2"].to_output_dict(), ensure_ascii=False)
