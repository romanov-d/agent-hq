"""Read-only, explicit local HTTP contract checks. No redirects, proxies, credentials or body disclosure."""
import http.client
import re
import time
import socket
import threading
from urllib.parse import urlsplit
from .review_git import require
from .review_reports import canonical,digest,keys,load

PATH=re.compile(r"/(?:[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*)?")
LIMIT=64*1024


def validate(spec):
    keys(spec,("schema","source","origin","cases"))
    require(spec["schema"]=="agenthq.qa.api/1" and spec["source"] in ("synthetic_fixture","trusted_local_fixture"),"unsupported API manifest")
    origin=spec["origin"]
    require(isinstance(origin,str) and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}",origin),"explicit 127.0.0.1 origin required")
    port=urlsplit(origin).port
    require(port is not None and 1024<=port<=65535,"unprivileged local port required")
    require(isinstance(spec["cases"],list) and 1<=len(spec["cases"])<=16,"declare 1–16 cases")
    ids=set()
    for case in spec["cases"]:
        keys(case,("id","method","path","status"),("json",))
        ident=case["id"];require(isinstance(ident,str) and re.fullmatch(r"[A-Za-z0-9_-]{1,48}",ident) and ident not in ids,"invalid or duplicate case ID");ids.add(ident)
        require(case["method"] in ("GET","HEAD") and isinstance(case["path"],str) and len(case["path"])<=180 and PATH.fullmatch(case["path"]),"read-only ordinary local route required")
        require(type(case["status"]) is int and 200<=case["status"]<=599 and not 300<=case["status"]<=399,"redirect expectations unsupported")
        require(("json" in case)==(case["method"]=="GET") and ("json" not in case or len(canonical(case["json"]))<=LIMIT),"GET requires a bounded expected JSON body; HEAD is status-only")
    return port


def run(spec):
    port=validate(spec)
    results=[]
    for case in spec["cases"]:
        start=time.monotonic();connection=http.client.HTTPConnection("127.0.0.1",port,timeout=4)
        result={"id":case["id"],"method":case["method"],"status":"incomplete","expected_status":case["status"],
                "input_sha256":digest(canonical(case))}
        timer=None;expired=threading.Event()
        try:
            connection.connect()
            sock=connection.sock
            def expire():
                expired.set()
                try:sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            timer=threading.Timer(6,expire);timer.daemon=True;timer.start()
            connection.request(case["method"],case["path"],headers={"Accept":"application/json","Connection":"close"})
            response=connection.getresponse();result["http_status"]=response.status
            # A redirect is a failing result, never followed.
            if 300<=response.status<=399:
                result.update(status="fail",reason="redirect refused")
            else:
                body=response.read(LIMIT+1)
                if len(body)>LIMIT:
                    result.update(status="incomplete",reason="response body exceeded limit")
                else:
                    result["response_sha256"]=digest(body);result["response_bytes"]=len(body)
                    match=response.status==case["status"]
                    if case["method"]=="GET":
                        ct=response.getheader("Content-Type","").split(";",1)[0].strip().lower()
                        try: match=match and ct=="application/json" and canonical(load(body))==canonical(case["json"])
                        except (ValueError,TypeError,RecursionError):match=False
                    else: match=match and not body
                    result["status"]="pass" if match else "fail"
        except (OSError,http.client.HTTPException,ValueError):
            result.update(status="incomplete",reason="local HTTP request did not complete")
        finally:
            if timer:timer.cancel()
            connection.close()
        if expired.is_set():
            result.update(status="incomplete",reason="local HTTP time budget exceeded")
        result["duration_ms"]=int((time.monotonic()-start)*1000);results.append(result)
    verdict="fail" if any(r["status"]=="fail" for r in results) else "pass" if all(r["status"]=="pass" for r in results) else "incomplete"
    return {"status":verdict,"source":spec["source"],"binding":"local runtime response; source commit not attested; supplemental only",
           "cases":results,"case_count":len(results)}
