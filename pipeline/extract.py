import asyncio
import json
import logging
import re
from collections.abc import Iterable
from pathlib import Path

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from .mapping import route_and_transform
from .utils import clean_json_string, dedup_extracted_tags

PROMPT_DIR = Path(__file__).parent.parent / "prompts"
SYSTEM_PROMPT = (PROMPT_DIR / "sysprompt.txt").read_text(encoding="utf-8")
USER_PROMPT = (PROMPT_DIR / "user_prompt.txt").read_text(encoding="utf-8").strip()
SUMMARY_SYSTEM_PROMPT = (PROMPT_DIR / "summary_system_prompt.txt").read_text(encoding="utf-8").strip()
SUMMARY_USER_PROMPT = (PROMPT_DIR / "summarize_context.txt").read_text(encoding="utf-8").strip()

logger = logging.getLogger("post_struct_engine.extract")


def _extract_json_array(raw_str: str) -> list:
    cleaned_str = clean_json_string(raw_str)
    try:
        start = cleaned_str.find('[')
        end = cleaned_str.rfind(']')
        if start != -1 and end != -1:
            return json.loads(cleaned_str[start:end + 1])
        return []
    except json.JSONDecodeError:
        logger.error(f"JSON 解析严重失败，原始文本: {cleaned_str[:50]}...")
        return []


def _render_user_prompt(batch: list[str], summary: str, recent: Iterable[str]) -> str:
    values = {
        "recent_content": "\n\n".join(recent),
        "summary_content": summary,
        "chunk_text": "\n".join(batch),
    }
    return "\n\n".join(
        section.format_map(values)
        for section in re.split(r"\n\n(?=## )", USER_PROMPT)
        if all(value or f"{{{key}}}" not in section for key, value in values.items())
    )


async def process_batch(
    llm: BaseChatModel, summary: str, batch: list[str], dov: str | None, *, recent: Iterable[str],
) -> dict:
    prompt = _render_user_prompt(batch, summary, recent)
    response = await llm.ainvoke([SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=prompt)])
    tags = dedup_extracted_tags(_extract_json_array(response.text))
    return route_and_transform(tags, dov)


async def update_summary(
    llm: BaseChatModel, previous: asyncio.Task[str] | None, batch: list[str],
) -> str:
    summary = await asyncio.shield(previous) if previous is not None else ""
    prompt = SUMMARY_USER_PROMPT.format(summary=summary, chunk_text="\n".join(batch))
    try:
        response = await llm.ainvoke([
            SystemMessage(content=SUMMARY_SYSTEM_PROMPT),
            HumanMessage(content=prompt),
        ])
        return response.text.strip() or summary
    except Exception as exc:
        logger.warning("滚动摘要生成失败，沿用上一份摘要 (%s)", type(exc).__name__)
        return summary
