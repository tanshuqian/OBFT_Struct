"""全链路离线端到端回归（假 LLM，不调真实模型）—— Task 1-4 综合。

用假 chat.completions.create 喂入 4 条生产日志场景的 LLM 输出（含重复），
走真实代码路径：extract() 解析 + 响应内去重 -> 重叠切片 -> all_tags 跨切片收敛
-> route_and_transform -> _apply_patch -> to_output_dict 序列化。
另模拟 0812UnitTest2.0 JSON 目录回写并审计 entity/postStruct。

运行：pytest tests/ -v
"""
import glob
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))

from main_struct import MainStructEngine, parse_input_file  # noqa: E402

RAW_A = [
    "选择剖手术的话也是39周，9周就要宝宝正足月",
    "就是假如说真的等到39周什么的",
    "也是要等到30周，对，也是到39周就要宝宝正足月",
]
FIX_A = [{"key": "分娩方式", "term": "患者计划择期剖宫产", "value": "执行", "raw": r}
         for r in RAW_A for _ in range(3)]  # 9 条重复，模拟生产故障
FIX_B = [
    {"key": "糖耐试验结果", "term": "患者糖耐试验结果正常", "value": "存在", "raw": "糖耐的话也是过关的哈，对"},
    {"key": "四维超声检查结果", "term": "患者四维超声检查结果正常", "value": "存在", "raw": "有四维检查都还好啊"},
]
FIX_C = [{"key": "胎心", "term": "患者胎心检测结果为正常", "value": "正常", "raw": "胎心率正常"}]
FIX_D = [
    {"key": "胎数", "term": "患者为第一胎", "value": "第一胎", "raw": "第一胎到现在了"},
    {"key": "早产", "term": "患者既往早产史", "value": "存在", "raw": "第一胎早产的对"},
    {"key": "糖尿病", "term": "患者存在妊娠期糖尿病", "value": "存在", "raw": "加血糖尿病"},
    {"key": "医嘱", "term": "医嘱予胎心监护", "value": "执行", "raw": "这个胎监就在做了吧"},
    {"key": "医嘱", "term": "医嘱予腹带穿戴", "value": "执行", "raw": "回去脱腹带穿起来了"},
    {"key": "主诉", "term": "患者出现恶心呕吐症状，持续2天", "value": "存在", "raw": "我这两天吃库没有痛啊"},
    {"key": "医嘱", "term": "医嘱嘱咐患者疼痛时勿喊叫", "value": "执行", "raw": "痛的时候别叫"},
]
FIX_E = [{"key": "传染病史", "term": f"患者否认{d}病史", "value": "否认", "raw": "肝炎梅毒结核这些都没有"}
         for d in ("乙肝", "梅毒", "结核")]
FIX_F = [{"key": "传染病史", "term": "患者存在乙肝病史", "value": "存在", "raw": "有乙肝，小三阳"}]

CASES = {
    "A_分娩方式重复": """D:我们就不太建议去滴催产素啊，上水囊啊，然后再去搞那么多。
D:但是因为这种睾的话，生下来就能够特别高，就没必要提前去准备什么抛卵之类的。对，等着就行了。发动了我们就随时试一下，如果没发动三十九周，我们再看看怎么杀。
P:发动，一般这种情况我我们就不太建议去滴催产素啊，上水囊啊，然后再去搞那么多，就是假如说真的等到39周什么的，因为其实要选择。
D:对，就是假如说真的等到39周什么的。
D:什么的，就是因为其实要选择剖手术的话也是39周，嗯嗯，也是要等到30周，对，也是到39周就要宝宝正停月，除非是中间有什么异常情况。
P:选择剖手术的话也是39周，9周就要宝宝正足月。""",
    "B_糖耐otherNote": """D:可以。
D:盆内的话也是过关的哈，嗯。
P:糖耐的话也是过关的哈，对。
D:这些检查都还好啊，没什么特别的，好不好？OK。
P:有四维检查都还好啊，没什么特别的好不好？OK，对。""",
    "C_胎心定性": """D:胎监倒是挺好的哈。
P:胎监倒是挺好的哈。
D:这个是正常的呀。
P:这个是正常的呀，胎心率正常。""",
    "D_胎数类型": """D:是啊，第一胎到现在了，胎心嗯。
P:第一胎早产的对，加血糖尿病。嗯，对。
P:就回去偷鸡蛋，看一下这个胎。
D:那就回去脱腹带穿起来了，这个胎监就在做了吧？是好的，我这两天吃库没有痛啊，痛的时候别叫。
P:胎监今天做了吧？是好的，吃吐还好，我这两天吃过没有弄啊。痛的时候别叫。""",
    "E_传染病史否认": """D:乙肝、梅毒、结核这些之前查过没有？
P:都没有，没得过这些病。""",
    "F_乙肝阳性": """D:之前有没有得过乙肝？
P:有乙肝，小三阳，在吃药控制。""",
}


def _resp(content: str):
    """构造与 openai 响应同形的假响应（仅需 choices[0].message.content）。"""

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


class _FakeCreate:
    """按切片内容关键词返回对应生产场景的 LLM 输出（含重复）。"""

    def __call__(self, **kwargs):
        chunk = kwargs["messages"][1]["content"]
        if kwargs.get("max_tokens") == 256:
            return _resp("患者本次妊娠30周，胎监正常")
        # 剥离摘要块，避免记忆里的关键词误触发 fixture
        chunk = chunk.split("## 本片对话")[-1]
        tags = []
        if any(k in chunk for k in ("剖手术", "剖宫产", "39周")):
            tags += FIX_A
        if "糖耐" in chunk:
            tags += FIX_B
        if "胎心率" in chunk or "胎监倒是挺好" in chunk:
            tags += FIX_C
        if "第一胎" in chunk or "脱腹带" in chunk:
            tags += FIX_D
        if "梅毒" in chunk:
            tags += FIX_E
        if "小三阳" in chunk:
            tags += FIX_F

        class M:
            content = json.dumps(tags, ensure_ascii=False)

        class C:
            message = M()

        class R:
            choices = [C()]

        return R()


class _AlwaysFakeCreate:
    """无论切片内容，固定返回全部 fixture（19 条含 9 重复），用于回写审计。"""

    def __call__(self, **kwargs):
        if kwargs.get("max_tokens") == 256:
            return _resp("患者本次妊娠30周")
        tags = FIX_A + FIX_B + FIX_C + FIX_D

        class M:
            content = json.dumps(tags, ensure_ascii=False)

        class C:
            message = M()

        class R:
            choices = [C()]

        return R()


def _make_engine(create):
    engine = MainStructEngine(lines_per_chunk=4)
    engine.llm.client.chat.completions.create = create
    return engine


def _run_case(name, text):
    engine = _make_engine(_FakeCreate())
    engine.init_session(name, None)
    _, all_tags = engine.process_raw_session(name, text)
    return all_tags, engine.state_buffer[name].to_output_dict()


def test_case_a_duplicates_converge():
    """2 个重叠切片各 9 条重复 -> entity 收敛 1 条。"""
    all_tags, _ = _run_case("A", CASES["A_分娩方式重复"])
    assert len(all_tags) == 1
    assert all_tags[0]["term"] == "患者计划择期剖宫产"


def test_case_b_othernote_no_redundancy():
    _, state = _run_case("B", CASES["B_糖耐otherNote"])
    note = state["hpi"]["otherNote"]
    assert note == "患者糖耐试验结果正常；患者四维超声检查结果正常"
    assert ": 存在" not in note


def test_case_c_fetal_heart_preserved():
    _, state = _run_case("C", CASES["C_胎心定性"])
    assert state["hpi"]["otherNote"] == "患者胎心检测结果为正常"
    assert state["gynecologicalExamination"]["fetusExam"] == []


def test_case_d_types_and_routing():
    all_tags, state = _run_case("D", CASES["D_胎数类型"])
    fc = state["obh"][0]["fetalcount"]
    assert not isinstance(fc, bool) and isinstance(fc, int) and fc == 1
    assert state["pmh"]["diabetes"]["status"] == 0
    assert "妊娠期糖尿病" in state["hpi"]["otherNote"]
    assert "恶心呕吐" in state["hpi"]["chiefcomplaint"]
    assert "腹带穿戴" in state["advice"]["prescription"]
    triples = [(t["key"], t["term"], t["value"]) for t in all_tags]
    assert len(triples) == len(set(triples)), "entity 不应有重复三元组"


def test_case_e_infectious_denial_split():
    """泛化否认逐条拆分：三条同 key 全部保留，不再落 otherNote。"""
    _, state = _run_case("E", CASES["E_传染病史否认"])
    sd = state["pmh"]["infectiousHistory"]
    assert sd["status"] == 0
    assert all(d in sd["details"] for d in ("乙肝", "梅毒", "结核"))
    assert state["pmh"]["otherNote"] is None
    json.dumps(state, ensure_ascii=False)


def test_case_f_infectious_positive():
    _, state = _run_case("F", CASES["F_乙肝阳性"])
    assert state["pmh"]["infectiousHistory"]["status"] == 1
    assert "乙肝" in state["pmh"]["infectiousHistory"]["details"]
    assert state["pmh"]["otherNote"] is None


def test_all_final_states_serializable():
    for name in CASES:
        _, state = _run_case(name, CASES[name])
        json.dumps(state, ensure_ascii=False)


# ---------------- 实验3: JSON 目录回写 + 审计 ----------------

def test_json_directory_writeback_audit(tmp_path):
    src_dir = Path(__file__).resolve().parents[1] / "data" / "input" / "0812UnitTest2.0"
    if not src_dir.is_dir():
        pytest.skip("data/input/0812UnitTest2.0 不存在")
    src_files = sorted(glob.glob(str(src_dir / "*.json")))[:1]
    assert src_files, "无可用源文件"
    import shutil
    shutil.copy(src_files[0], tmp_path)

    engine = _make_engine(_AlwaysFakeCreate())
    for session in parse_input_file(tmp_path):
        engine.init_session(session["session_id"], None)
        _, all_tags = engine.process_raw_session(session["session_id"], session["text"])
        sf = session["source_file"]
        data = json.loads(sf.read_text(encoding="utf-8"))
        data["entity"] = all_tags
        data["postStruct"] = engine.state_buffer[session["session_id"]].to_output_dict()
        sf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    for f in glob.glob(str(tmp_path / "*.json")):
        d = json.load(open(f, encoding="utf-8"))
        ent = d.get("entity") or []
        seen = {}
        for item in ent:
            if isinstance(item, dict) and all(k in item for k in ("key", "term", "value")):
                t = tuple(str(item[k]).strip() for k in ("key", "term", "value"))
                seen[t] = seen.get(t, 0) + 1
        assert not any(v > 1 for v in seen.values()), f"entity 含重复三元组: {seen}"
        on = ((d.get("postStruct") or {}).get("hpi") or {}).get("otherNote") or ""
        assert not re.search(r"[:：]\s*(存在|否认|执行)", on), f"otherNote 冗余: {on}"
        for e in (d.get("postStruct") or {}).get("obh") or []:
            fc = e.get("fetalcount")
            assert fc is None or (not isinstance(fc, bool) and isinstance(fc, int)), f"fetalcount 非 int: {fc!r}"
