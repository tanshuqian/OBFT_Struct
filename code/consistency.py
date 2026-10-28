"""一致性决策审计日志（sidecar）。

规则层（mapping 历史提及路由、stage2_4 覆盖守卫）与编排层（摘要失败等）把决策
记录到内存，由 main_struct 在写输出时落盘为 JSONL。绝不写入 entity / postStruct，
下游消费口径不受影响。

设计为模块级内存缓冲：项目为单线程批处理，一次运行只落一次盘；未调用 record 时
零开销，直接调用 route_and_transform / _apply_patch 的既有测试与离线回放不受影响。
"""
import json
from datetime import datetime
from pathlib import Path
from typing import List

_events: List[dict] = []
_MAX_EVENTS = 10000


def record(**event) -> None:
    """记录一条一致性决策。字段约定：category/domain/field/label/decision/reason 等。"""
    if len(_events) >= _MAX_EVENTS:
        return
    event.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
    _events.append(event)


def drain() -> List[dict]:
    """取出并清空缓冲区。"""
    events = list(_events)
    _events.clear()
    return events


def write_jsonl(path, events: List[dict] = None):
    """把事件追加写入 JSONL；无事件时不创建文件。"""
    events = drain() if events is None else list(events)
    if not events:
        return None
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
    return path
