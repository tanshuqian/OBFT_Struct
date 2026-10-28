"""通用会话聚合：把同一患者/同一次就诊的 ASR 片段聚成一个处理组。

本模块零医疗字段知识——只做元数据补全、分组排序、编排与回写：
分组依据（患者号/就诊日期/片段序号/起始秒）与状态、摘要的传递均为通用机制，
字段级语义全部留在 mapping / stage2_4 的配置与规则里。

对外只依赖 engine 的三个原语：init_session / process_fragment / _finalize_session_state。
"""
import json
import re
from pathlib import Path
from typing import List, Tuple

from utils import dedup_extracted_tags

_PATIENT_RE = re.compile(r"^(\d+)_")
_VISIT_RE = re.compile(r"^\d+_(\d{8})_")
_PART_RE = re.compile(r"_part(\d+)_")
_SEGMENT_RE = re.compile(r"_(?:seg|clip)_(\d+)-(\d+)")

_DEFAULT_PART = 10 ** 6


def enrich_session_metadata(sessions: List[dict]) -> List[dict]:
    """补 patient_id / visit_date / part_index / segment_start（仅内存，不回写源文件）。

    - patient_id：文件名 ^(\\d+)_ 前缀，无前缀为 None
    - visit_date：文件名 ^\\d+_(\\d{8})_
    - part_index：_part(\\d+)_，缺省 10^6（排在有序片段之后）
    - segment_start：已有 meta.segmentStart 则保留，否则取文件名 seg/clip 起始秒
    """
    for session in sessions:
        name = str(session.get("session_id") or "")
        match = _PATIENT_RE.match(name)
        session["patient_id"] = match.group(1) if match else None
        match = _VISIT_RE.match(name)
        session["visit_date"] = match.group(1) if match else None
        match = _PART_RE.search(name)
        session["part_index"] = int(match.group(1)) if match else _DEFAULT_PART
        start = session.get("segment_start")
        if start is None:
            match = _SEGMENT_RE.search(name)
            start = float(match.group(1)) if match else 0.0
        session["segment_start"] = float(start)
    return sessions


def _derive_dov(session: dict) -> str | None:
    """就诊日期：显式 dov 优先，其次由文件名日期 YYYYMMDD 派生（用于日期标准化/一致性校验）。"""
    if session.get("dov"):
        return session.get("dov")
    visit_date = str(session.get("visit_date") or "")
    if len(visit_date) == 8 and visit_date.isdigit():
        return f"{visit_date[:4]}-{visit_date[4:6]}-{visit_date[6:]}"
    return None


def _fragment_sort_key(session: dict) -> tuple:
    return (
        session.get("part_index") or _DEFAULT_PART,
        float(session.get("segment_start") or 0.0),
        str(session.get("session_id") or ""),
    )


def group_sessions_by_patient(sessions: List[dict]) -> List[Tuple[str, List[dict]]]:
    """按患者聚合；同患者多个就诊日期自动拆组；无患者号的文件单独成组。

    返回 [(group_key, [fragment, ...]), ...]，组内按 (part_index, segment_start, session_id) 排序。
    """
    by_patient: dict = {}
    order: List[str] = []
    for session in sessions:
        patient_id = session.get("patient_id")
        key = patient_id if patient_id else f"file:{session.get('session_id')}"
        if key not in by_patient:
            by_patient[key] = []
            order.append(key)
        by_patient[key].append(session)

    groups: List[Tuple[str, List[dict]]] = []
    for key in order:
        fragments = by_patient[key]
        if not key.startswith("file:"):
            dates = sorted({s.get("visit_date") for s in fragments if s.get("visit_date")})
            if len(dates) > 1:
                # 同一患者多次就诊：按日期拆组，防止跨就诊合并
                for date in dates:
                    sub = [s for s in fragments if s.get("visit_date") == date]
                    if sub:
                        groups.append((f"{key}#{date}", sorted(sub, key=_fragment_sort_key)))
                undated = [s for s in fragments if not s.get("visit_date")]
                if undated:
                    groups.append((key, sorted(undated, key=_fragment_sort_key)))
                continue
        groups.append((key, sorted(fragments, key=_fragment_sort_key)))
    return groups


def write_json_source(source_file, entity: list, post_struct: dict) -> None:
    """把 entity / postStruct 回写至源 JSON（保留其余字段）。"""
    source_file = Path(source_file)
    data = json.loads(source_file.read_text(encoding="utf-8"))
    data["entity"] = entity
    data["postStruct"] = post_struct
    source_file.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _write_snapshot(fragment: dict, entity: list, snapshot: dict, output_dir: Path) -> None:
    entity = dedup_extracted_tags(entity)  # 重叠切片重复在此收敛（与逐会话路径一致）
    source_file = fragment.get("source_file")
    if source_file is not None:
        write_json_source(source_file, entity, snapshot)
        print(f"✅ {fragment['session_id']} 已回写至源文件: {source_file}")
        return
    output_file = Path(output_dir) / f"{fragment['session_id']}.json"
    output_file.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ {fragment['session_id']} 已保存至: {output_file}")


def run_grouped_sessions(engine, sessions: List[dict], *,
                         output_dir: Path, dov: str = None) -> Tuple[int, float, int]:
    """按患者分组处理：组内共享状态与滚动摘要，逐片段回写增量快照。

    最后一个片段在组末兜底（主诉）后回写组最终状态。
    返回 (处理片段数, LLM 总耗时, 组数)。
    """
    enrich_session_metadata(sessions)
    groups = group_sessions_by_patient(sessions)
    total_llm_time = 0.0
    processed = 0

    for group_key, fragments in groups:
        print(f"\n========== 患者组 {group_key}（{len(fragments)} 个片段） ==========")
        engine.init_session(group_key, dov or _derive_dov(fragments[0]))

        last_payload = None
        for index, fragment in enumerate(fragments):
            print(f"\n---------- 片段 {index + 1}/{len(fragments)}: {fragment['session_id']} ----------")
            llm_time, tags = engine.process_fragment(
                group_key, fragment["text"],
                source_file=fragment.get("source_file"),
                fragment_index=index,
            )
            total_llm_time += llm_time
            processed += 1

            state = engine.state_buffer[group_key]
            snapshot = state.model_copy(
                deep=True, update={"sessionId": fragment["session_id"]}
            ).to_output_dict()
            last_payload = (fragment, tags, snapshot)

            # 非最后片段：处理完立即回写（写盘即终值，无事后改写）
            if index < len(fragments) - 1:
                _write_snapshot(fragment, tags, snapshot, output_dir)

        # 组末兜底后，最后片段承载组最终状态
        engine._finalize_session_state(engine.state_buffer[group_key])
        if last_payload is not None:
            fragment, tags, _ = last_payload
            final_snapshot = engine.state_buffer[group_key].model_copy(
                deep=True, update={"sessionId": fragment["session_id"]}
            ).to_output_dict()
            _write_snapshot(fragment, tags, final_snapshot, output_dir)

    return processed, total_llm_time, len(groups)
