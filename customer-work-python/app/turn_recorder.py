"""Per-turn framework callbacks: timing and status only, no arguments or results."""
import re
import threading
from langchain_core.callbacks import BaseCallbackHandler
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from .customer import now_ms
from .db import SessionLocal
from .models import AgentTurnObservation,ToolExecutionObservation


class TurnRecorder(BaseCallbackHandler):
    def __init__(self,identity):
        super().__init__()
        self.identity=identity
        self.kinds={}
        self.partial=False
        self.knowledge=None
        self._lock=threading.RLock()

    @classmethod
    def start(cls,runtime,user_id,session_id,message_id,token):
        if not (token and session_id and message_id): return None
        from .knowledge_runtime import active_identity
        try:
            with SessionLocal() as db:
                active_identity(db,runtime,user_id,session_id,message_id,token)
                if db.get(AgentTurnObservation,message_id): return None
                db.add(AgentTurnObservation(message_id=message_id,session_id=session_id,user_id=user_id,agent_id=runtime.agent_id,
                    agent_revision=runtime.agent_revision,model_name=runtime.model,status='PROCESSING',tool_capture_status='STARTED',
                    knowledge_capture_status='STARTED',started_at_ms=now_ms()))
                db.commit()
            return cls(message_id)
        except Exception:
            return None

    def prompt(self,text):
        from .prompt_versions import fingerprint
        try:
            with SessionLocal() as db:
                turn=db.get(AgentTurnObservation,self.identity)
                if turn: turn.prompt_fingerprint=fingerprint(text); db.commit()
        except SQLAlchemyError: self.partial=True

    def on_tool_start(self,serialized,input_str,*,run_id,**kwargs):
        name=serialized.get('name') if isinstance(serialized,dict) else None
        name=name if isinstance(name,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',name) else 'UNKNOWN'
        try:
            with self._lock,SessionLocal() as db:
                if db.get(ToolExecutionObservation,str(run_id)): return
                db.add(ToolExecutionObservation(id=str(run_id),message_id=self.identity,tool_name=name,
                    tool_kind=self.kinds.get(name,'FRAMEWORK'),status='STARTED',started_at_ms=now_ms()))
                db.commit()
        except SQLAlchemyError: self.partial=True

    def end(self,run_id,status):
        try:
            with self._lock,SessionLocal() as db:
                row=db.get(ToolExecutionObservation,str(run_id))
                if row and row.message_id==self.identity and row.status=='STARTED':
                    row.status=status; row.finished_at_ms=now_ms(); db.commit()
                elif row is None: self.partial=True
        except SQLAlchemyError: self.partial=True

    def on_tool_end(self,output,*,run_id,**kwargs):
        self.end(run_id,'FAILED' if getattr(output,'status',None)=='error' else 'SUCCEEDED')

    def on_tool_error(self,error,*,run_id,**kwargs): self.end(run_id,'FAILED')

    def finish(self,status):
        try:
            with self._lock,SessionLocal() as db:
                row=db.get(AgentTurnObservation,self.identity)
                if not row: return
                unfinished=db.scalar(select(ToolExecutionObservation.id).where(ToolExecutionObservation.message_id==self.identity,
                    ToolExecutionObservation.status=='STARTED').limit(1))
                row.status=status; row.finished_at_ms=now_ms()
                row.tool_capture_status='PARTIAL' if status=='CANCELLED' or self.partial or unfinished else 'COMPLETE'
                row.knowledge_capture_status='COMPLETE' if status!='CANCELLED' and self.knowledge and self.knowledge.capture_complete else 'PARTIAL'
                db.commit()
        except SQLAlchemyError: pass
