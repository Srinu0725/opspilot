"""Bounded supervisor for independent sources and conditional downstream stages.

The existing synchronous investigator calls this from a worker thread. A fixed
shared pool bounds parallel local tool execution; a timed-out synchronous tool
cannot be killed, so its eventual output is discarded and its slot stays busy
until it actually exits. Do not connect remote tools without transport deadlines.
"""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from threading import BoundedSemaphore
from time import perf_counter
import logging

from app.investigation_agents.investigation_state import AgentOutput, AgentTrace, InvestigationState

log = logging.getLogger("opspilot.supervisor")
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="opspilot-agent")
_SLOTS = BoundedSemaphore(16)


def _submit(operation):
    if not _SLOTS.acquire(blocking=False):
        return None
    try:
        future = _POOL.submit(operation)
    except BaseException:
        _SLOTS.release()
        raise
    future.add_done_callback(lambda _: _SLOTS.release())
    return future


class InvestigationSupervisor:
    def __init__(self, state: InvestigationState, *, tool_budget_seconds=12.0, progress=None):
        self.state = state
        self.progress = progress
        self.started = perf_counter()
        self.deadline = self.started + tool_budget_seconds

    def _publish(self,event):
        if self.progress:
            try:
                self.progress(event)
            except Exception:
                # Progress delivery cannot fail an investigation.
                log.warning("Progress callback unavailable")

    def mark_running(self,name):
        self._publish({"agent":name,"status":"running","elapsed_ms":0,"detail":"Agent running.","observations":0})

    def _invoke(self, name, operation, fallback):
        self.mark_running(name)
        started = perf_counter()
        try:
            output = operation()
            if not isinstance(output, AgentOutput):
                raise TypeError("Agent must return AgentOutput")
        except Exception as exc:
            log.warning("agent=%s failure_type=%s", name, type(exc).__name__)
            output = AgentOutput(fallback, "failed", "Source failed; its output was excluded.")
        trace = AgentTrace(agent=name, status=output.status, detail=output.detail,
                           observations=output.observations, elapsed_ms=round((perf_counter()-started)*1000))
        return output.data, trace

    def collect(self, agents):
        """Execute independent agents concurrently and merge in declared order."""
        jobs = [(agent.name, lambda agent=agent: agent.run(self.state), fallback)
                for agent, fallback in agents]
        return self._group(jobs)

    def stage(self, name, operation, fallback):
        return self._group([(name, operation, fallback)])[name]

    def _group(self, jobs):
        started = perf_counter()
        futures = {}
        for name, fn, fallback in jobs:
            if self.deadline > perf_counter():
                self._publish({"agent":name,"status":"queued","elapsed_ms":0,"detail":"Scheduled.","observations":0})
                futures[name] = _submit(lambda n=name, op=fn, f=fallback: self._invoke(n, op, f))
            else:
                futures[name] = None
        pending = {f for f in futures.values() if f is not None}
        finished = {}
        while pending:
            done, pending = wait(pending, timeout=max(0,self.deadline-perf_counter()),return_when=FIRST_COMPLETED)
            for future in done:
                data,trace=future.result()
                finished[future]=(data,trace)
                self._publish(trace.model_dump(mode="json"))
            if not done or self.deadline<=perf_counter():
                break
        output = {}
        for name, _, fallback in jobs:
            future = futures[name]
            if future in finished:
                data, trace = finished[future]
            else:
                if future is not None:
                    future.cancel()
                data = fallback
                trace = AgentTrace(agent=name, status="timeout" if future is not None or self.deadline <= perf_counter() else "failed",
                                   detail="Tool deadline reached or worker capacity unavailable; output excluded.",
                                   elapsed_ms=round((perf_counter()-started)*1000))
                self._publish(trace.model_dump(mode="json"))
            self.state.traces.append(trace)
            self.state.outputs[name] = data
            output[name] = data
        return output

    def skip(self, name, reason):
        self.record(name,"skipped",0,reason)

    def record(self, name, status, elapsed_ms, detail, observations=0):
        trace=AgentTrace(agent=name,status=status,elapsed_ms=elapsed_ms,detail=detail,observations=observations)
        self.state.traces.append(trace)
        self._publish(trace.model_dump(mode="json"))

    def export(self):
        return {"version": "1.0", "strategy": "bounded_parallel_supervisor",
                "elapsed_ms": round((perf_counter()-self.started)*1000),
                "agents": self.state.export()}
