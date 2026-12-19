"""Read-only adapters for the opt-in, isolated OpsPilot telemetry laboratory.

Endpoint locations come from backend operator configuration, never from incident
input. We accept only the one known lab service and fixed query shapes.
"""
from datetime import datetime, timedelta, timezone
import math
import os
import re

import httpx

from app.observability.base import ObservabilityProvider
from app.observability.local import LocalObservabilityProvider

LAB_SERVICE = "lab-payment-api"
METRIC_PREFIX = "opspilot_lab_"
METRIC_NAMES = ("p50_ms","p95_ms","p99_ms","database_latency_ms","error_rate_percent","requests_per_second")
SOURCE = "runtime_lab"
MAX_WINDOW = timedelta(hours=2)


def lab_enabled():
    return os.getenv("OPSPILOT_LAB_ENABLED","0") == "1"


def window(start, end):
    def parse(value):
        dt=datetime.fromisoformat(value.replace("Z","+00:00"))
        if dt.tzinfo is None:
            dt=dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    end_dt=parse(end) if end else datetime.now(timezone.utc)
    start_dt=parse(start) if start else end_dt-timedelta(minutes=2)
    if not timedelta(0)<end_dt-start_dt<=MAX_WINDOW:
        raise ValueError("Live lab window must be positive and no longer than two hours.")
    return start_dt,end_dt


def iso(ts):
    return datetime.fromtimestamp(ts,timezone.utc).isoformat()


class LabObservabilityProvider(ObservabilityProvider):
    def __init__(self, transport=None):
        self.transport=transport
        self.prom=os.getenv("OPSPILOT_PROMETHEUS_URL","http://127.0.0.1:9095").rstrip("/")
        self.loki=os.getenv("OPSPILOT_LOKI_URL","http://127.0.0.1:3105").rstrip("/")
        self.tempo=os.getenv("OPSPILOT_TEMPO_URL","http://127.0.0.1:3205").rstrip("/")

    @staticmethod
    def _check(service):
        if service != LAB_SERVICE:
            raise ValueError("Live lab provider only serves lab-payment-api.")

    def _get(self,url,path,params):
        try:
            with httpx.Client(transport=self.transport,timeout=httpx.Timeout(3.5,connect=1.5),follow_redirects=False,trust_env=False) as client:
                response=client.get(url+path,params=params)
                response.raise_for_status()
                data=response.json()
            if not isinstance(data,dict):
                raise ValueError
            return data
        except (httpx.HTTPError,ValueError) as exc:
            # Never expose external error bodies or configured URLs.
            raise RuntimeError("Lab telemetry source unavailable.") from None

    def get_service_metrics(self,service,start_time=None,end_time=None):
        self._check(service)
        start,end=window(start_time,end_time)
        step=max(5,math.ceil((end-start).total_seconds()/360))
        metric_match="|".join(METRIC_PREFIX+n for n in METRIC_NAMES)
        query='{__name__=~"'+metric_match+'",service="'+LAB_SERVICE+'"}'
        result=self._get(self.prom,"/api/v1/query_range",
                         {"query":query,"start":start.timestamp(),"end":end.timestamp(),"step":step,"timeout":"3s","lookback_delta":"12s"})
        if result.get("status")!="success" or result.get("data",{}).get("resultType")!="matrix":
            raise RuntimeError("Invalid metrics response.")
        by_timestamp={}
        seen=set()
        for series in result["data"].get("result",[])[:24]:
            labels=series.get("metric",{})
            name=labels.get("__name__","")
            if labels.get("service")!=service or name not in {METRIC_PREFIX+x for x in METRIC_NAMES}:
                continue
            if name in seen:
                # Do not silently combine unrelated replicas.
                raise RuntimeError("Ambiguous metric series for laboratory service.")
            seen.add(name)
            for pair in series.get("values",[])[:400]:
                try:
                    ts,value=float(pair[0]),float(pair[1])
                    if not (math.isfinite(ts) and math.isfinite(value) and start.timestamp()-1e-6<=ts<=end.timestamp()+1e-6):
                        continue
                    key=iso(ts)
                except (ValueError,TypeError,IndexError,OverflowError,OSError):
                    continue
                row=by_timestamp.setdefault(ts,{"timestamp":key})
                row[name.removeprefix(METRIC_PREFIX)]=value
        return {"service":service,"source":SOURCE,"metrics":[r for _,r in sorted(by_timestamp.items())],
                "start_time":start.isoformat(),"end_time":end.isoformat(),"step_seconds":step}

    def search_logs(self,service,keyword=None,start_time=None,end_time=None):
        self._check(service)
        start,end=window(start_time,end_time)
        result=self._get(self.loki,"/loki/api/v1/query_range",{
            "query":'{service="'+LAB_SERVICE+'",environment="isolated-lab"}',
            "start":str(int(start.timestamp()*1e9)),"end":str(int(end.timestamp()*1e9)),
            "limit":200,"direction":"backward"})
        if result.get("status")!="success" or result.get("data",{}).get("resultType")!="streams":
            raise RuntimeError("Invalid logs response.")
        lines=[]
        for series in result["data"].get("result",[])[:200]:
            labels=series.get("stream",{})
            if labels.get("service")!=service or labels.get("environment")!="isolated-lab":
                continue
            for pair in series.get("values",[])[:200]:
                try:
                    ts=int(pair[0])/1e9
                    if not start.timestamp()<=ts<end.timestamp() or not isinstance(pair[1],str):continue
                    raw=pair[1].replace("\r"," ").replace("\n"," ")[:2000]
                    if keyword and keyword.casefold() not in raw.casefold():continue
                    lines.append((ts,iso(ts)+" "+raw))
                except (ValueError,TypeError,IndexError,OverflowError,OSError):
                    continue
        return [line for _,line in sorted(lines)[-200:]]

    def get_recent_deployment(self,service):
        self._check(service)
        # Injecting a lab fault is not a real deployment event.
        return {"error":"No deployment system configured for the isolated lab."}

    def search_traces(self,service,start_time=None,end_time=None):
        self._check(service)
        start,end=window(start_time,end_time)
        # Tempo's bounded search is not ordered by latency. Explicitly sample
        # slow requests before supplementing with an unfiltered sample.
        query='{ resource.service.name = "'+LAB_SERVICE+'"'
        params={"start":str(int(start.timestamp())),"end":str(math.ceil(end.timestamp())),"limit":40}
        batches=[]
        for q in (query+' && trace:duration > 100ms }',query+' }'):
            try:
                batches.append(self._get(self.tempo,"/api/search",{**params,"q":q}))
            except RuntimeError:
                continue
        if not batches:
            raise RuntimeError("Lab trace search unavailable.")
        output=[]
        seen=set()
        for trace in [t for batch in batches for t in batch.get("traces",[])[:40]]:
            if trace.get("rootServiceName")!=service:continue
            trace_id=trace.get("traceID","")
            if not isinstance(trace_id,str) or trace_id in seen or not re.fullmatch("[0-9a-fA-F]{32}",trace_id):continue
            try:
                ts=int(trace["startTimeUnixNano"])/1e9
                length=float(trace["durationMs"])
                if not math.isfinite(length) or length<0 or not start.timestamp()<=ts<=end.timestamp():continue
                seen.add(trace_id)
                output.append({"trace_id":trace_id,"timestamp":iso(ts),"duration_ms":round(length,2),
                               "operation":str(trace.get("rootTraceName",""))[:160]})
            except (ValueError,KeyError,TypeError,OverflowError,OSError):continue
        return sorted(output,key=lambda r:r["duration_ms"],reverse=True)[:40]


class RoutedObservabilityProvider(ObservabilityProvider):
    """Preserves demo mode and never falls back to demo data for the lab service."""
    def __init__(self,local=None,lab=None):
        self.local=local or LocalObservabilityProvider()
        self.lab=lab or LabObservabilityProvider()

    def source_for(self,service):
        return SOURCE if service==LAB_SERVICE else "local_fixture"

    def supports_traces(self,service):
        return service==LAB_SERVICE and lab_enabled()

    def get_service_metrics(self,service,start_time=None,end_time=None):
        if service!=LAB_SERVICE:
            return {**self.local.get_service_metrics(service,start_time,end_time),"source":"local_fixture"}
        if not lab_enabled():
            return {"service":service,"source":SOURCE,"metrics":[],"error":"Isolated telemetry lab is disabled."}
        return self.lab.get_service_metrics(service,start_time,end_time)

    def search_logs(self,service,keyword=None,start_time=None,end_time=None):
        if service!=LAB_SERVICE:
            return self.local.search_logs(service,keyword,start_time,end_time)
        if not lab_enabled():
            return []
        return self.lab.search_logs(service,keyword,start_time,end_time)

    def get_recent_deployment(self,service):
        if service!=LAB_SERVICE:
            return self.local.get_recent_deployment(service)
        return self.lab.get_recent_deployment(service)

    def search_traces(self,service,start_time=None,end_time=None):
        if not self.supports_traces(service):return []
        return self.lab.search_traces(service,start_time,end_time)
