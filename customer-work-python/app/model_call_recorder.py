"""Record observed model invocations without storing prompts, answers or credentials."""
import logging
import time
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from .db import SessionLocal
from .models import ModelCallObservation
from .subject_quota import record_tokens

logger = logging.getLogger(__name__)


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def reported_usage(response) -> tuple[int | None, int | None, int | None]:
    """Only trust explicitly reported nonnegative token counts from one generation."""
    groups = getattr(response, 'generations', None)
    if not isinstance(groups, list) or len(groups) != 1 or len(groups[0]) != 1:
        return None, None, None
    usage = getattr(getattr(groups[0][0], 'message', None), 'usage_metadata', None)
    if not isinstance(usage, dict):
        return None, None, None
    def valid(key):
        value = usage.get(key)
        return value if type(value) is int and 0 <= value <= 2_147_483_647 else None
    return valid('input_tokens'), valid('output_tokens'), valid('total_tokens')


class ModelCallRecorder(BaseCallbackHandler):
    """One callback instance per authenticated request; logging failures never expose provider details."""
    def __init__(self, session_id: str, message_id: str, model_name: str, quota_subject=None):
        super().__init__()
        self.session_id = session_id
        self.message_id = message_id
        self.model_name = model_name[:128]
        self.quota_subject = quota_subject

    def _start(self, run_id: UUID) -> None:
        try:
            with SessionLocal() as db:
                if db.get(ModelCallObservation, str(run_id)):
                    return
                db.add(ModelCallObservation(id=str(run_id), session_id=self.session_id, message_id=self.message_id,
                                            model_name=self.model_name, started_at_ms=now_ms(), status='STARTED'))
                db.commit()
        except SQLAlchemyError:
            logger.warning('模型调用统计暂不可用')

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self._start(run_id)

    def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
        self._start(run_id)

    def _finish(self, run_id: UUID, status: str, usage=(None, None, None)) -> None:
        try:
            with SessionLocal() as db:
                db.execute(update(ModelCallObservation).where(
                    ModelCallObservation.id == str(run_id), ModelCallObservation.status == 'STARTED'
                ).values(status=status, finished_at_ms=now_ms(), input_tokens=usage[0], output_tokens=usage[1],
                         total_tokens=usage[2]))
                db.commit()
        except SQLAlchemyError:
            logger.warning('模型调用统计暂不可用')
        if self.quota_subject is not None:
            total = (usage[0] or 0) + (usage[1] or 0)
            if total > 0:
                record_tokens(self.quota_subject, total)

    def on_llm_end(self, response, *, run_id, **kwargs):
        self._finish(run_id, 'SUCCEEDED', reported_usage(response))

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._finish(run_id, 'FAILED')
