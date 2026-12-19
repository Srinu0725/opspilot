"""Self-contained disposable workload generator; never talks to production."""
from collections import deque
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue, Full
from threading import Lock, Thread
from urllib.request import Request, build_opener, ProxyHandler
import json
import math
import os
import secrets
import sqlite3
import time

SERVICE = "lab-payment-api"
MODES = {"healthy", "query_regression", "downstream_timeout"}
LOCK = Lock()
SAMPLES = deque(maxlen=3000)
EXPORTS = Queue(maxsize=256)
MODE = "healthy"
CHANGED_AT = datetime.now(timezone.utc).isoformat()
WINDOW_SECONDS = 30
_DIRECT_HTTP = build_opener(ProxyHandler({}))


def percentile(values, quantile):
    return sorted(values)[max(0, math.ceil(len(values)*quantile)-1)]


def metric_text():
    now = time.monotonic()
    with LOCK:
        rows = [r for r in SAMPLES if now-r[0] <= WINDOW_SECONDS]
    if not rows:
        return "# No completed workload observations yet\n"
    request = [r[1] for r in rows]
    db = [r[2] for r in rows]
    # Rolling-window measured gauges, not a histogram extrapolation.
    values = {
        "p50_ms": percentile(request,.5), "p95_ms": percentile(request,.95),
        "p99_ms": percentile(request,.99), "database_latency_ms": percentile(db,.95),
        "error_rate_percent": 100*sum(r[3] for r in rows)/len(rows),
        "requests_per_second": len(rows)/max(1, min(WINDOW_SECONDS, now-rows[0][0])),
    }
    return "".join(f'# TYPE opspilot_lab_{name} gauge\nopspilot_lab_{name}{{service="{SERVICE}"}} {value:.6f}\n'
                   for name,value in values.items())


def _deliver(url, payload):
    if not url:
        return
    try:
        body=json.dumps(payload).encode()
        with _DIRECT_HTTP.open(Request(url,data=body,headers={"Content-Type":"application/json"}),timeout=2) as response:
            response.read(1024)
    except Exception as exc:
        print(f"Telemetry export unavailable: {type(exc).__name__}", flush=True)


def exporter():
    while True:
        log, trace = EXPORTS.get()
        try:
            _deliver(os.getenv("LOKI_PUSH_URL"), log)
            _deliver(os.getenv("OTLP_TRACE_URL"), trace)
        finally:
            EXPORTS.task_done()


def _span(trace_id, span_id, name, start, end, parent=None, error=False):
    span={"traceId":trace_id,"spanId":span_id,"name":name,"kind":1,
          "startTimeUnixNano":str(start),"endTimeUnixNano":str(end),
          "status":{"code":2 if error else 1}}
    if parent:
        span["parentSpanId"]=parent
    return span


def workload():
    with LOCK:
        mode=MODE
    begin=time.time_ns()
    tick=time.perf_counter()
    db_start=time.time_ns()
    db_tick=time.perf_counter()
    # Real SQLite operation, with deliberately injected delay in this stage.
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE payments (id INTEGER, status TEXT)")
        database.execute("INSERT INTO payments VALUES (1,'ok')")
        if mode=="query_regression":
            time.sleep(.42)
        else:
            time.sleep(.008)
        database.execute("SELECT status FROM payments WHERE id=1").fetchone()
    db_ms=(time.perf_counter()-db_tick)*1000
    db_end=time.time_ns()
    time.sleep(.012)
    dep_start=time.time_ns()
    if mode=="downstream_timeout":
        time.sleep(.38)
    dep_end=time.time_ns()
    failed=mode=="downstream_timeout"
    elapsed=(time.perf_counter()-tick)*1000
    finish=time.time_ns()
    with LOCK:
        SAMPLES.append((time.monotonic(),elapsed,db_ms,failed))
    trace_id=secrets.token_hex(16)
    root=secrets.token_hex(8)
    if failed:
        message="ERROR upstream timeout simulated by isolated workload"
    elif db_ms>=100:
        message=f"WARN database query latency={db_ms:.1f}ms query=payment_lookup injected_lab_delay"
    else:
        message=f"INFO payment request completed latency={elapsed:.1f}ms"
    message += f" trace_id={trace_id}"
    log={"streams":[{"stream":{"service":SERVICE,"environment":"isolated-lab"},
                     "values":[[str(finish),message]]}]}
    spans=[_span(trace_id,root,"GET /work",begin,finish,error=failed),
           _span(trace_id,secrets.token_hex(8),"sqlite.payment_lookup",db_start,db_end,parent=root),
           _span(trace_id,secrets.token_hex(8),"simulated.downstream",dep_start,dep_end,parent=root,error=failed)]
    trace={"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":SERVICE}},
              {"key":"deployment.environment.name","value":{"stringValue":"isolated-lab"}}]},
              "scopeSpans":[{"scope":{"name":"opspilot-lab"},"spans":spans}]}]}
    try:
        EXPORTS.put_nowait((log,trace))
    except Full:
        print("Lab telemetry queue is full; sample export dropped.",flush=True)
    return 504 if failed else 200, {"service":SERVICE,"trace_id":trace_id,"duration_ms":round(elapsed,2)}


class Handler(BaseHTTPRequestHandler):
    def reply(self,status,body,content_type="application/json"):
        raw=(json.dumps(body) if content_type=="application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path=="/metrics":
            return self.reply(200,metric_text(),"text/plain; version=0.0.4")
        if self.path=="/work":
            return self.reply(*workload())
        if self.path=="/health":
            with LOCK:
                snapshot={"service":SERVICE,"mode":MODE,"changed_at":CHANGED_AT,"laboratory":True}
            return self.reply(200,snapshot)
        return self.reply(404,{"error":"not found"})

    def do_POST(self):
        global MODE,CHANGED_AT
        if self.path!="/mode":
            return self.reply(404,{"error":"not found"})
        # Loopback-published local test control only. No browser CORS, no arbitrary commands.
        if self.headers.get("Content-Type","").split(";")[0]!="application/json":
            return self.reply(415,{"error":"JSON required"})
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 1<=size<=256:raise ValueError
            mode=json.loads(self.rfile.read(size))["mode"]
            if not isinstance(mode,str) or mode not in MODES:raise ValueError
        except (ValueError,KeyError,TypeError):
            return self.reply(400,{"error":"invalid laboratory mode"})
        with LOCK:
            MODE=mode
            CHANGED_AT=datetime.now(timezone.utc).isoformat()
            snapshot={"service":SERVICE,"mode":MODE,"changed_at":CHANGED_AT,"laboratory":True}
        return self.reply(200,snapshot)

    def log_message(self,*args):
        pass


def traffic(port):
    while True:
        try:
            with _DIRECT_HTTP.open(f"http://127.0.0.1:{port}/work",timeout=2) as response:
                response.read()
        except Exception:
            pass
        time.sleep(.20)


def main():
    port=int(os.getenv("LAB_PORT","8080"))
    server=ThreadingHTTPServer(("0.0.0.0",port),Handler)
    Thread(target=exporter,daemon=True).start()
    Thread(target=traffic,args=(port,),daemon=True).start()
    print(f"Isolated workload running on {port}",flush=True)
    server.serve_forever()


if __name__=="__main__":
    main()
