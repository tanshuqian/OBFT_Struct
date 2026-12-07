import asyncio
from collections import deque

from langchain_core.language_models.chat_models import BaseChatModel

from .pipeline.extract import process_batch, update_summary
from .pipeline.schema import MedicalRecord



class PostStructurer:
    """缓冲会话消息，逐片更新病历。"""

    def __init__(self, llm: BaseChatModel,batch_size:int = 5, recent_chunks:int = 1):
        self.llm = llm
        self.message_buffer: list[str] = []
        self.medical_record = MedicalRecord()
        self._overlap: list[str] = []
        self._recent: deque[str] = deque(maxlen=recent_chunks)
        self._summaries: deque[asyncio.Task[str]] = deque(maxlen=recent_chunks + 1)
        self.batch_size = batch_size
        self.recent_chunks = recent_chunks

    async def process(self, message: str) -> dict | None:
        self.message_buffer.append(message)
        if len(self.message_buffer) + len(self._overlap) < self.batch_size:
            return None
        return await self._process_buffer()

    async def process_remaining(self) -> dict | None:
        if self.message_buffer:
            return await self._process_buffer()
        return None

    async def _process_buffer(self) -> dict:
        batch = self._overlap + self.message_buffer
        # 最近两片用原文，其前一片用累计摘要。
        summary = await asyncio.shield(self._summaries[0]) if len(self._summaries) > self.recent_chunks else ""
        previous = self._summaries[-1] if self._summaries else None
        task = asyncio.create_task(update_summary(self.llm, previous, batch))
        try:
            patch = await process_batch(self.llm, summary, batch, self.medical_record.dov, recent=self._recent)
            self.medical_record.apply_patch(patch)
        except (Exception, asyncio.CancelledError):
            task.cancel()
            raise

        self._summaries.append(task)
        self._recent.append("\n".join(batch))
        self._overlap = batch[-1:]
        self.message_buffer.clear()
        return patch

    def get_summary(self):
        return self.medical_record.get_summary()
