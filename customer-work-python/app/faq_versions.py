"""Immutable FAQ snapshots; current enable/delete state still controls all historical previews."""
import json
from fastapi import HTTPException
from sqlalchemy import select
from .managed_knowledge import digest
from .models import FaqRevision,RuntimeSelection


def fingerprint(question,answer,source):
    return digest(json.dumps([question,answer,source],ensure_ascii=True,separators=(',',':')))


def lock_runtime(db):
    if db.scalar(select(RuntimeSelection).where(RuntimeSelection.id==1).with_for_update()) is None:
        from sqlalchemy.exc import IntegrityError
        try:
            with db.begin_nested():
                db.add(RuntimeSelection(id=1,revision=1)); db.flush()
        except IntegrityError: pass
        db.scalar(select(RuntimeSelection).where(RuntimeSelection.id==1).with_for_update())


def snapshot(db,faq):
    version=db.scalar(select(FaqRevision).where(FaqRevision.faq_id==faq.id,FaqRevision.revision==faq.revision).with_for_update())
    expected=fingerprint(faq.question,faq.answer,faq.source)
    if version is not None:
        if version.content_hash!=expected: raise HTTPException(409,'FAQ 历史版本不一致')
        return version
    version=FaqRevision(faq_id=faq.id,revision=faq.revision,question=faq.question,answer=faq.answer,source=faq.source,content_hash=expected)
    db.add(version); db.flush()
    return version
