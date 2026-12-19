"""Bounded process-local progress snapshots for the existing incident poll endpoint."""
from collections import OrderedDict
from threading import Lock
from time import monotonic

_TERMINAL={"completed","partial","no_data","failed","timeout","skipped","fallback"}
_LOCK=Lock()
_RUNS=OrderedDict()
MAX_RUNS=128
TTL=300


def _prune(now):
    for key in list(_RUNS):
        if now-_RUNS[key][0]>TTL:
            _RUNS.pop(key,None)
    while len(_RUNS)>MAX_RUNS:
        _RUNS.popitem(last=False)


def callback(incident_id):
    with _LOCK:
        now=monotonic()
        _RUNS[incident_id]=(now,{})
        _RUNS.move_to_end(incident_id)
        _prune(now)
    def emit(event):
        with _LOCK:
            found=_RUNS.get(incident_id)
            if found is None:return
            _,agents=found
            name=event.get("agent")
            if not isinstance(name,str):return
            if agents.get(name,{}).get("status") in _TERMINAL:return
            agents[name]=dict(event)
            _RUNS[incident_id]=(monotonic(),agents)
            _RUNS.move_to_end(incident_id)
    return emit


def snapshot(incident_id):
    with _LOCK:
        _prune(monotonic())
        entry=_RUNS.get(incident_id)
        return [dict(x) for x in entry[1].values()] if entry else []


def finish(incident_id):
    with _LOCK:
        _RUNS.pop(incident_id,None)
