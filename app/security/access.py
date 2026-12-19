"""Opt-in named bearer keys for local/single-team use, not an identity provider."""
from dataclasses import dataclass
import hmac
import json
import os
import re

from fastapi import HTTPException, Request
from fastapi.security.utils import get_authorization_scheme_param


@dataclass(frozen=True)
class Principal:
    name: str
    role: str


def configured():
    return os.getenv("OPSPILOT_ACCESS_KEYS") is not None


def users():
    raw=os.getenv("OPSPILOT_ACCESS_KEYS")
    if raw is None:
        return None
    try:
        records=json.loads(raw)
        if not isinstance(records,dict) or not records or len(records)>100:
            raise ValueError
        keys=set()
        for name,entry in records.items():
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",name) or not isinstance(entry,dict) or set(entry)!={"token","role"}:
                raise ValueError
            if entry["role"] not in {"viewer","engineer","operator"}:
                raise ValueError
            token=entry["token"]
            if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,200}",token) or token in keys:
                raise ValueError
            keys.add(token)
        return records
    except (TypeError,ValueError):
        raise HTTPException(503,"Workspace access configuration is invalid.") from None


def authenticate(header):
    records=users()
    if records is None:
        return Principal("local-development","operator")
    scheme, token=get_authorization_scheme_param(header or "")
    matched=None
    if scheme.lower()=="bearer" and 32<=len(token)<=200:
        for name,entry in records.items():
            if hmac.compare_digest(token.encode(),entry["token"].encode()):
                matched=Principal(name,entry["role"])
    if not matched:
        raise HTTPException(401,"Workspace credential required.",headers={"WWW-Authenticate":"Bearer"})
    return matched


def require_access(request: Request):
    path=request.url.path.rstrip("/")
    if request.method=="OPTIONS" or path in {"/health","/ready"}:
        return
    principal=authenticate(request.headers.get("authorization"))
    request.state.principal=principal
    if not configured():
        return
    # Explicit allowlist for viewer; POST runbook is a read-only search.
    if request.method in {"GET","HEAD"} or (request.method=="POST" and path=="/api/runbook"):
        return
    if principal.role=="viewer":
        raise HTTPException(403,"Engineer or operator access required.")
    if path.endswith("/reviews") and principal.role!="operator":
        raise HTTPException(403,"Operator access required.")
    # The bridge permits model/tool calls and is operator-only in secured mode.
    if path=="/api/mcp/call" and principal.role!="operator":
        raise HTTPException(403,"Operator access required.")


def actor(request: Request):
    return getattr(request.state,"principal",Principal("local-development","operator")).name
