"""Transactional durable read-only investigation queue.

Claims use compare-and-set, not an in-process mutex. Every state write after
claim is fenced by its unique lease token. A crashed worker can be reclaimed;
an expired or cancelled worker cannot overwrite a newer report.
"""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from time import monotonic
from uuid import uuid4

from sqlalchemy import and_, or_, select, update
from app.db.models import IncidentDB, InvestigationJobDB as Job, JobAuditDB
from app.db.session import AsyncSessionLocal
from app.incidents.progress import callback, snapshot, finish
from app.observability.investigator import IncidentInvestigator

MAX_ATTEMPTS=3
LEASE_SECONDS=45
HEARTBEAT_SECONDS=1
RUN_BUDGET_SECONDS=90
log=logging.getLogger(__name__)


def utcnow():
    return datetime.now(timezone.utc)


def audit(session,incident_id,actor,event,attempt,now):
    session.add(JobAuditDB(event_id=str(uuid4()),incident_id=incident_id,actor=actor,
                           event=event,attempt=attempt,created_at=now))


@dataclass(frozen=True)
class Claim:
    incident_id: str
    token: str
    attempt: int
    payload: dict


def _eligible(now):
    return or_(and_(Job.state=="queued",Job.available_at<=now),
               and_(Job.state=="running",Job.lease_until<=now))


async def enqueue(session, *, incident_id, service, description, severity, start_time, end_time,
                  metadata, actor, report_text=None):
    now=utcnow()
    payload={"service":service,"description":report_text if report_text is not None else description,
             "start_time":start_time.isoformat() if start_time else None,"end_time":end_time.isoformat() if end_time else None,
             "upload":report_text is not None}
    incident=IncidentDB(incident_id=incident_id,service=service,status="CREATED",stage="QUEUED",severity=severity,
                         description=description,start_time=start_time,end_time=end_time,created_at=now,metadata_json=metadata)
    session.add(incident)
    await session.flush()
    session.add(Job(incident_id=incident_id,state="queued",payload=payload,attempt=0,available_at=now,
                    actor=actor,updated_at=now,progress=[]))
    audit(session,incident_id,actor,"queued",0,now)
    await session.commit()
    return incident


class JobStore:
    def __init__(self,factory=AsyncSessionLocal):
        self.factory=factory

    async def claim(self,now=None):
        now=now or utcnow()
        async with self.factory() as session:
            # A bounded scan avoids starving other jobs during competing claims.
            rows=(await session.execute(select(Job.incident_id,Job.attempt,Job.payload)
                    .where(_eligible(now)).order_by(Job.available_at,Job.incident_id).limit(8))).all()
            for i,attempt,payload in rows:
                token=str(uuid4())
                exhausted=attempt>=MAX_ATTEMPTS
                values=dict(state="failed" if exhausted else "running",lease_token=None if exhausted else token,
                            lease_until=None if exhausted else now+timedelta(seconds=LEASE_SECONDS),
                            attempt=attempt if exhausted else attempt+1,updated_at=now,progress=[])
                if exhausted:values["payload"]={}
                r=await session.execute(update(Job).where(Job.incident_id==i,Job.attempt==attempt,_eligible(now)).values(**values))
                if not r.rowcount:
                    continue
                if exhausted:
                    await session.execute(update(IncidentDB).where(IncidentDB.incident_id==i).values(
                        status="FAILED",stage="FAILED",failed_at=now,error="Investigation retry budget exhausted."))
                    audit(session,i,"worker","retry_exhausted",attempt,now)
                    await session.commit()
                    continue
                await session.execute(update(IncidentDB).where(IncidentDB.incident_id==i).values(
                    status="INVESTIGATING",stage="COLLECTING_EVIDENCE",started_at=now,error=None,failed_at=None))
                audit(session,i,"worker","claimed",attempt+1,now)
                await session.commit()
                return Claim(i,token,attempt+1,payload)
        return None

    def _owned(self,claim,now):
        return and_(Job.incident_id==claim.incident_id,Job.state=="running",
                    Job.lease_token==claim.token,Job.lease_until>now)

    async def heartbeat(self,claim,progress,now=None):
        now=now or utcnow()
        async with self.factory() as session:
            r=await session.execute(update(Job).where(self._owned(claim,now)).values(
                lease_until=now+timedelta(seconds=LEASE_SECONDS),progress=progress,updated_at=now))
            await session.commit()
            return bool(r.rowcount)

    async def complete(self,claim,report,now=None):
        now=now or utcnow()
        async with self.factory() as session:
            r=await session.execute(update(Job).where(self._owned(claim,now)).values(
                state="completed",lease_token=None,lease_until=None,progress=[],updated_at=now,payload={}))
            if not r.rowcount:return False
            await session.execute(update(IncidentDB).where(IncidentDB.incident_id==claim.incident_id).values(
                status="COMPLETED",stage="REPORT_GENERATED",report=report,completed_at=now,error=None))
            audit(session,claim.incident_id,"worker","completed",claim.attempt,now)
            await session.commit()
            return True

    async def retry(self,claim,*,now=None,shutdown=False):
        now=now or utcnow()
        terminal=claim.attempt>=MAX_ATTEMPTS
        # Raw exception messages can contain confidential upstream content.
        error="Investigation failed after retries." if terminal else None
        async with self.factory() as session:
            values=dict(state="failed" if terminal else "queued",available_at=now+timedelta(seconds=0 if shutdown else 2**claim.attempt),
                        lease_token=None,lease_until=None,progress=[],updated_at=now)
            if terminal:values["payload"]={}
            r=await session.execute(update(Job).where(self._owned(claim,now)).values(**values))
            if not r.rowcount:return False
            await session.execute(update(IncidentDB).where(IncidentDB.incident_id==claim.incident_id).values(
                status="FAILED" if terminal else "CREATED",stage="FAILED" if terminal else "RETRY_QUEUED",
                failed_at=now if terminal else None,error=error))
            audit(session,claim.incident_id,"worker","failed" if terminal else "released" if shutdown else "retry_queued",claim.attempt,now)
            await session.commit()
            return True

    async def cancel(self,incident_id,actor):
        now=utcnow()
        async with self.factory() as session:
            r=await session.execute(update(Job).where(Job.incident_id==incident_id,Job.state.in_(["queued","running"])).values(
                state="cancelled",lease_token=None,lease_until=None,progress=[],updated_at=now,payload={}).returning(Job.attempt))
            attempt=r.scalar_one_or_none()
            if attempt is None:
                job=await session.get(Job,incident_id)
                return "missing" if job is None else job.state
            await session.execute(update(IncidentDB).where(IncidentDB.incident_id==incident_id).values(
                status="CANCELLED",stage="CANCELLED",completed_at=now,error=None))
            audit(session,incident_id,actor,"cancelled",attempt,now)
            await session.commit()
            return "cancelled"


def _report(claim,progress):
    p=claim.payload
    result=IncidentInvestigator().investigate(service=p["service"],start_time=p["start_time"],end_time=p["end_time"],
                                               incident_report=p["description"],progress=progress)
    final={**result.get("final_report",result),**{k:result[k] for k in (
        "metrics","baseline_metrics","metric_analysis","logs","reported_incident_context","analysis_mode") if k in result}}
    if p.get("upload"):
        final["incident_report"]={"source":"user_uploaded_report","report_received":True,"report_length":len(p["description"]),"verified":False}
    return final


class DurableWorker:
    def __init__(self,store=None,run=None):
        self.store=store or JobStore()
        self.run=run or _report

    async def process(self,claim):
        # Per-attempt key so late callbacks from abandoned attempts cannot pollute a retry.
        key=claim.incident_id+":"+claim.token
        emit=callback(key)
        task=asyncio.create_task(asyncio.to_thread(self.run,claim,emit))
        deadline=monotonic()+RUN_BUDGET_SECONDS
        try:
            while True:
                done,_=await asyncio.wait({task},timeout=HEARTBEAT_SECONDS)
                if done:
                    await self.store.complete(claim,task.result())
                    return
                if not await self.store.heartbeat(claim,snapshot(key)):
                    # Work in an already running thread is cooperative/read-only.
                    return
                if monotonic()>=deadline:
                    await self.store.retry(claim)
                    return
        except asyncio.CancelledError:
            # If DB is unavailable, the lease will still expire.
            try:await self.store.retry(claim,shutdown=True)
            except Exception:log.warning("Job release failed; lease will expire.")
            raise
        except Exception:
            log.warning("Investigation attempt failed; retry policy applies.")
            await self.store.retry(claim)
        finally:
            if not task.done():task.cancel()
            # Consume task exceptions even when the lease was lost.
            await asyncio.gather(task,return_exceptions=True)
            finish(key)

    async def start(self):
        log.info("Durable incident worker started.")
        while True:
            try:
                claim=await self.store.claim()
                if claim:
                    await self.process(claim)
                else:
                    await asyncio.sleep(.5)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Incident job storage unavailable; retrying.")
                await asyncio.sleep(2)
