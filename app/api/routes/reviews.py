"""Local operator review of immutable diagnostic proposals. No action executor."""
from datetime import datetime, timezone
import hmac
import os
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from app.security.access import configured, authenticate
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.db.models import IncidentDB, DiagnosticReviewDB
from app.db.session import get_db

router=APIRouter(prefix="/incidents",tags=["diagnostic-reviews"])


def authorize(authorization: str | None = Header(default=None)):
    if configured():
        principal=authenticate(authorization)
        if principal.role!="operator":
            raise HTTPException(403,"Operator access required.")
        return principal.name
    token=os.getenv("OPSPILOT_REVIEW_TOKEN","")
    if len(token)<32:
        raise HTTPException(503,"Local diagnostic review is disabled. Configure OPSPILOT_REVIEW_TOKEN.")
    supplied=authorization or ""
    if len(supplied)>512 or not hmac.compare_digest(supplied.encode(),("Bearer "+token).encode()):
        raise HTTPException(401,"Operator review credential required.",headers={"WWW-Authenticate":"Bearer"})
    return "local-operator"


class ReviewRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    action_id: str=Field(min_length=1,max_length=64)
    decision: Literal["approved","rejected"]
    reason: str=Field(min_length=1,max_length=500)


def record_dict(record):
    return {"incident_id":record.incident_id,"action_id":record.action_id,"decision":record.decision,
            "reason":record.reason,"proposal":record.proposal,"reviewer":record.reviewer,
            "reviewed_at":record.reviewed_at,"execution_enabled":False}


async def incident_for(session,incident_id):
    incident=await session.get(IncidentDB,incident_id)
    if not incident:
        raise HTTPException(404,"Incident not found.")
    return incident


@router.get("/{incident_id}/reviews",dependencies=[Depends(authorize)])
async def list_reviews(incident_id: str, session: AsyncSession=Depends(get_db)):
    await incident_for(session,incident_id)
    result=await session.execute(select(DiagnosticReviewDB).where(DiagnosticReviewDB.incident_id==incident_id).order_by(DiagnosticReviewDB.reviewed_at))
    return {"reviews":[record_dict(r) for r in result.scalars()]}


@router.post("/{incident_id}/reviews")
async def submit_review(incident_id: str, request: ReviewRequest, session: AsyncSession=Depends(get_db), reviewer: str=Depends(authorize)):
    incident=await incident_for(session,incident_id)
    if incident.status!="COMPLETED" or not isinstance(incident.report,dict):
        raise HTTPException(409,"Wait for a completed investigation.")
    report=incident.report
    actions=report.get("proposed_actions")
    if not isinstance(actions,list):
        actions=(report.get("final_report") or {}).get("proposed_actions",[])
    action=next((a for a in actions if isinstance(a,dict) and a.get("id")==request.action_id),None)
    if not action or action.get("risk")!="operator_review" or action.get("execution_enabled") is not False or action.get("status")!="proposed":
        raise HTTPException(422,"Action is not a persisted, review-required diagnostic proposal.")
    key=(incident_id,request.action_id)
    existing=await session.get(DiagnosticReviewDB,key)
    if existing:
        if existing.decision==request.decision and existing.reason==request.reason:
            return record_dict(existing)
        raise HTTPException(409,"A decision was already recorded and cannot be overwritten.")
    record=DiagnosticReviewDB(incident_id=incident_id,action_id=request.action_id,
                              decision=request.decision,reason=request.reason,
                              proposal=str(action.get("description",""))[:2000],
                              reviewer=reviewer,reviewed_at=datetime.now(timezone.utc))
    session.add(record)
    try:
        await session.commit()
    except IntegrityError:
        # Concurrent requests share the composite primary key. Preserve the first decision.
        await session.rollback()
        existing=await session.get(DiagnosticReviewDB,key)
        if existing and existing.decision==request.decision and existing.reason==request.reason:
            return record_dict(existing)
        raise HTTPException(409,"A decision was already recorded and cannot be overwritten.") from None
    await session.refresh(record)
    return record_dict(record)
