"""Disposable localhost UI fixture using actual P4 history/time/usage APIs.

Only synthetic records. Test-only mutation of fixture DB permits drift/rebind
checks; neither endpoint is part of the application/server integration.
"""
from contextlib import closing
from datetime import date,timedelta
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import json
import hashlib
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import agenthq
# Local lane development can point at actual parallel A/B/C source roots;
# integrated repository uses its own modules without these paths.
for extra in os.environ.get('AGENTHQ_EXTRA_PATHS','').split(os.pathsep):
    if extra:agenthq.__path__.append(extra)
from agenthq import core,mission,project_history,project_activity_metrics,usage_normalization,providers,run_monitor,usage_ledger,workbench

ASSETS=Path(__file__).resolve().parents[1]/'agenthq'/'dashboard'
ALLOWED={'base.css','pickers.css','project-workspace.css','icons.js','project-picker.js','project-workspace.js'}


def project(conn,slug,name):
    with conn:
        pid=conn.execute('''INSERT INTO projects(slug,name,path,summary,note,created_at,updated_at) VALUES(?,?,?,?,?,?,?)''',
            (slug,name,'/private/fixture/'+slug,'Useful scoped summary','Latest known work','2025-01-01 10:00:00','2025-12-01 10:00:00')).lastrowid
    return pid,conn.execute('SELECT scope_token FROM projects WHERE id=?',(pid,)).fetchone()[0]


def populate(conn,pid,scope,label,journal_count,task_count,session_count):
    with conn:
        root=conn.execute('INSERT INTO tasks(project_id,title,status,priority,due,created_at,body) VALUES(?,?,?,?,?,?,?)',
            (pid,label+' open blocker','blocked',0,'2025-01-01','2025-01-01 10:00:00','private hidden raw prompt')).lastrowid
        for i in range(task_count-1):
            when=str(date(2025,1,1)+timedelta(days=i))+' 10:00:00'
            conn.execute('INSERT INTO tasks(project_id,title,status,created_at,done_at) VALUES(?,?,?,?,?)',
                (pid,f'{label} history task {i}','done' if i%2 else 'drop',when,when))
        for i in range(journal_count):
            when=str(date(2025,1,1)+timedelta(days=i//4))+' 10:00:00'
            conn.execute('INSERT INTO entries(ts,project_id,task_id,kind,text,actor,session_id,turn_id) VALUES(?,?,?,?,?,?,?,?)',
                (when,pid,root,'result' if i%2 else 'note',f'{label} journal item {i}','codex','private session identifier','private turn identifier'))
        for i in range(session_count):
            when=str(date(2025,1,1)+timedelta(days=i//3))+' 10:00:00'
            conn.execute('INSERT INTO sessions(project_id,session_id,cwd,started_at,ended_at,provider,archived,imported) VALUES(?,?,?,?,?,?,?,?)',
                (pid,'private native session /'+str(pid)+'-'+str(i),'/private/fixture/working',when,when if i%2 else None,'codex',i%2,i%3==0))
    mid=mission.create_mission(conn,pid,label+' delivery')['id'];tid=mission.add_task(conn,mid,label+' typed work',checks=[{'argv':['fixture-check'],'timeout':5}])['id']
    job=mission.claim_next(conn,mid,'fixture-owner');child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(0.03)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    obs=run_monitor.Observation(conn,job);obs.start()
    try:exit_code=child.wait(timeout=5)
    finally:
        if child.poll() is None:child.kill();child.wait()
    obs.stopped(exit_code)
    providers.record_run(conn,job,{'provider':'codex','model':'gpt-fixture','role':'tester'},
        {'session_id':'private provider session','outcome':'completed','events':3,'observed_terminal':True,'native_usage':{'input_tokens':17,'output_tokens':7,'cached_input_tokens':2,'reasoning_output_tokens':1}})
    commit='%040x'%job['attempt_id'];mission.checkpoint(conn,tid,job['lease_token'],commit,'/private/fixture/attempt');mission.finish_attempt(conn,tid,job['lease_token'],'review');mission.record_verification(conn,tid,job['attempt_id'],commit,True,[{'argv':['fixture-check'],'exit_code':0}])
    record={'provider':'openai','receipt_sha256':'%064x'%job['attempt_id'],'attempt_id':job['attempt_id'],'reported_at':int(time.time()),'input_tokens':10,'output_tokens':3,'cached_input_tokens':None,'cost_usd_micros':None}
    bundle={'schema':1,'source':'normalized_provider_export','project_id':pid,'project_token':scope,'records':[record]};usage_ledger.attach(conn,bundle,usage_ledger.digest(bundle))
    # Two synthetic account domains are deliberately ambiguous for one attempt.
    # The UI must show withheld receipts, not an empty source or a summed total.
    def digest(value):return hashlib.sha256((label+value).encode()).hexdigest()
    now=int(time.time()); raw=dict.fromkeys(usage_normalization._RAW_FIELDS); raw.update(input_tokens=12,output_tokens=2)
    normalized=[]; billing=[]
    for i in range(2):
        account=digest('account'+str(i));req=digest('request'+str(i))
        normalized.append(dict(issuer='openai',provider='codex',account_sha256=account,event_sha256=digest('event'+str(i)),request_sha256=req,attempt_id=job['attempt_id'],scope='request',requested_model='fixture',resolved_model='gpt-fixture',service_tier='standard',region='global',billing_mode='api',usage_at=now-10,observed_at=now,modality='text',semantics='openai-inclusive-v1',usage=raw))
        usage_normalization.authorize_billing_account(conn,pid,scope,'openai',account,allow_link=True)
        billing.append(dict(issuer='openai',account_sha256=account,line_sha256=digest('bill'+str(i)),kind='subscription_fee',unit='currency_micros',currency='USD',amount_micros=(i+1)*1000000,period_start=now-20,period_end=now-5,allocation='account_level',attempt_id=None,request_sha256=None))
    normal_bundle=dict(schema=2,source='synthetic_fixture',project_id=pid,project_token=scope,records=normalized)
    usage_normalization.attach(conn,normal_bundle,usage_normalization.digest(normal_bundle),allow_import=True)
    bill_bundle=dict(schema=2,source='synthetic_billing_fixture',project_id=pid,project_token=scope,records=billing)
    usage_normalization.attach_billing(conn,bill_bundle,usage_normalization.billing_digest(bill_bundle),allow_import=True)
    return {'root':root,'mission':mid,'attempt':job['attempt_id'],'task':tid,'sha':commit}


def main():
    with tempfile.TemporaryDirectory(prefix='agenthq-project-browser-') as tmp:
        db=Path(tmp)/'fixture.sqlite'
        with closing(core.connect(str(db))) as cn:
            a,at=project(cn,'orbit-support','Orbit Support Bot');b,bt=project(cn,'orbit-alt','Orbit Support Alt')
            arows=populate(cn,a,at,'Alpha',335,77,225);populate(cn,b,bt,'Beta',31,30,7)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send(self,status,raw,mimetype='application/json'):
                self.send_response(status);self.send_header('Content-Type',mimetype);self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                route=urlsplit(self.path).path
                if route=='/':
                    with closing(core.connect(str(db))) as c:s=core.state(c)
                    raw=json.dumps(s,ensure_ascii=True).replace('<','\\u003c')
                    html='<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Scoped project fixture</title><link rel="stylesheet" href="/assets/base.css"><link rel="stylesheet" href="/assets/pickers.css"><link rel="stylesheet" href="/assets/project-workspace.css"></head><body><main id="app"></main><script>var S='+raw+',F={},SECT={all:"All"},open=null,missionChoice=0,missionTaskChoice=0,missionFilter="all",inspectedRuns=new Map(),sysJournalProject="",jk="";function render(){const a=document.getElementById("app");if(projectWorkspaceLocation()){a.innerHTML=ProjectWorkspace();return}a.replaceChildren();let h=document.createElement("h1");h.textContent="Projects";a.append(h);for(const p of S.projects){const b=document.createElement("button");b.type="button";b.textContent=p.name;b.onclick=()=>navigateProjectWorkspace(p.id,p.scope_token,"summary");a.append(b)}}function navigateProjectWorkspace(i,t,tab){history.pushState(null,"",projectWorkspaceURL(i,t,tab));render()}function leaveProjectWorkspace(){history.pushState(null,"",location.pathname+"#projects");render()}function navigate(v){window.fixtureNavigated=v;leaveProjectWorkspace()}function openTask(i){window.fixtureOpenedTask=i;}function renderDrawer(){window.fixtureOpenedDrawer=open;}async function pickerSelectBoard(id,go){window.fixtureBoard=id;leaveProjectWorkspace();}window.addEventListener("popstate",render);</script><script src="/assets/icons.js"></script><script src="/assets/project-picker.js"></script><script src="/assets/project-workspace.js"></script><script>render()</script></body></html>'
                    self.send(200,html.encode(),'text/html');return
                file=route[8:] if route.startswith('/assets/') else ''
                if file in ALLOWED:self.send(200,(ASSETS/file).read_bytes(),'text/css' if file.endswith('.css') else 'application/javascript');return
                self.send(404,b'{}')
            def do_POST(self):
                try:
                    n=int(self.headers.get('Content-Length','0'));obj=json.loads(self.rfile.read(n));assert 0<n<=65536
                    with closing(core.connect(str(db))) as c:
                        if self.path=='/fixture/drift':
                            with c:c.execute('INSERT INTO entries(ts,project_id,kind,text,actor) VALUES(?,?,?,?,?)',('2026-01-01 10:00:00',a,'note','Alpha fixture new row','me'))
                            result={'fixture_only':True}
                        elif self.path=='/fixture/rebind':
                            with c:c.execute('UPDATE projects SET path=? WHERE id=?',('/private/fixture/rebound',b))
                            result={'fixture_only':True}
                        elif self.path=='/api/action' and self.headers.get('X-AgentHQ')=='1':
                            action=obj.pop('action');pid=obj.pop('project_id');token=obj.pop('project_token')
                            if action=='project_history_summary' and not obj:result=project_history.summary(c,pid,token)
                            elif action=='project_history_page':result=project_history.page(c,pid,token,**obj)
                            elif action=='project_runtime_report':result=project_activity_metrics.report(c,pid,token,**obj)
                            elif action=='project_usage_report':result=usage_normalization.report(c,pid,token,**obj)
                            else:raise ValueError('Unsupported fixture action')
                        else:raise ValueError('Unsupported fixture route')
                    self.send(200,json.dumps(result).encode())
                except workbench.Conflict as e:self.send(409,json.dumps({'error':str(e)}).encode())
                except Exception as e:self.send(400,json.dumps({'error':'Fixture read failed: '+type(e).__name__}).encode())
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        print(json.dumps({'origin':f'http://127.0.0.1:{server.server_port}','a':a,'at':at,'b':b,'bt':bt,'arows':arows}),flush=True)
        try:server.serve_forever()
        finally:server.server_close()

if __name__=='__main__':main()
