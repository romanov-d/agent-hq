"""Local authenticated organization appearance defaults, not a remote sync service.

Only validated metadata-free canonical PNGs are persisted. The browser decodes
source JPEG/WebP/PNG and strips metadata, never sends original files or URLs.
Organization defaults remain separate from personal browser settings and policy.
"""
import base64
import binascii
import hashlib
import math
import re
import struct
import zlib

from . import audit_ledger, team_access
from .review_reports import canonical, load

BRAND_SCHEMA='agenthq.branding/v1'
THEME_SCHEMA='agenthq.appearance/v1'
MARKER='team-branding/1'
MAX_REVISIONS=64
MAX_BODY_BYTES=2300000
EVENT_PREFIX='6272616e642d7631'  # brand-v1, domain-separated audit target IDs
FIELDS=('background','sidebar','panel','surface','text','muted','accent')
PNG_PREFIX='data:image/png;base64,'
BOUNDS={'logo':(256,256,350000),'banner':(960,320,1300000)}
PNG_MAGIC=b'\x89PNG\r\n\x1a\n'
HEX=re.compile(r'[a-f0-9]{64}\Z')
COLOR=re.compile(r'#[a-fA-F0-9]{6}\Z')
FORBIDDEN=re.compile(r'[<>\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069\ud800-\udfff]')


def need(ok,msg):
    if not ok:raise ValueError(msg)


def _text(value,maximum):
    need(type(value) is str and 0<len(value.strip())<=maximum and not FORBIDDEN.search(value),'Invalid appearance label')
    return value.strip()


def _sha(value):return hashlib.sha256(canonical(value)).hexdigest()


def _png(value,kind):
    # Accept only canonical PNG in the shared store. Source image decoding and
    # re-encoding takes place in the browser, not in this server or Python.
    maxw,maxh,maxbytes=BOUNDS[kind]
    need(type(value) is str and value.startswith(PNG_PREFIX) and len(value)<=len(PNG_PREFIX)+4*((maxbytes+2)//3),'Invalid bounded PNG data')
    encoded=value[len(PNG_PREFIX):]
    try:data=base64.b64decode(encoded,validate=True)
    except (ValueError,binascii.Error):raise ValueError('Invalid PNG base64') from None
    need(base64.b64encode(data).decode('ascii')==encoded and len(data)<=maxbytes and data.startswith(PNG_MAGIC),'Invalid PNG signature/size')
    pos=8;header=None;chunks=[];end=False
    while pos<len(data):
        need(len(data)-pos>=12,'Truncated PNG chunk')
        size=struct.unpack_from('!I',data,pos)[0];kind_bytes=data[pos+4:pos+8];tail=pos+12+size
        need(tail<=len(data),'Truncated PNG chunk')
        payload=data[pos+8:pos+8+size];crc=struct.unpack_from('!I',data,pos+8+size)[0]
        need((zlib.crc32(kind_bytes+payload)&0xffffffff)==crc,'Corrupt PNG CRC')
        if kind_bytes==b'IHDR':
            need(pos==8 and header is None and size==13,'Invalid PNG header')
            width,height,depth,color,compression,filter_method,interlace=struct.unpack('!IIBBBBB',payload)
            need(1<=width<=maxw and 1<=height<=maxh and depth==8 and color in (2,6) and compression==filter_method==interlace==0,
                 'PNG dimensions or decoded format unsupported')
            header=(width,height,3 if color==2 else 4)
        elif kind_bytes==b'IDAT':
            need(header and not end and size>0,'Invalid PNG data order');chunks.append(payload)
        elif kind_bytes==b'IEND':
            need(header and chunks and not end and size==0 and tail==len(data),'Invalid PNG end');end=True
        else:raise ValueError('PNG metadata or unsupported chunk rejected')
        pos=tail
    need(header and chunks and end,'Incomplete PNG')
    width,height,channels=header;stride=width*channels+1;expected=height*stride
    try:
        decode=zlib.decompressobj();pixels=decode.decompress(b''.join(chunks),expected+1)
    except zlib.error:raise ValueError('Invalid PNG compressed data') from None
    need(len(pixels)==expected and decode.eof and not decode.unconsumed_tail and not decode.unused_data,'PNG decoded length mismatch')
    need(all(pixels[i] in (0,1,2,3,4) for i in range(0,expected,stride)),'Invalid PNG scanline filter')
    return value


def normalize_brand(value):
    if value is None:return None
    need(type(value) is dict and set(value)=={'schema','title','logo','banner'} and value['schema']==BRAND_SCHEMA,'Unsupported branding schema')
    return {'schema':BRAND_SCHEMA,'title':None if value['title'] is None else _text(value['title'],48),
            'logo':None if value['logo'] is None else _png(value['logo'],'logo'),
            'banner':None if value['banner'] is None else _png(value['banner'],'banner')}


def _rgb(value):return tuple(int(value[i:i+2],16) for i in (1,3,5))


def _luminance(value):
    rgb=(v/255 for v in _rgb(value));return sum((x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4)*weight for x,weight in zip(rgb,(.2126,.7152,.0722)))


def _contrast(a,b):
    x,y=_luminance(a),_luminance(b);return (max(x,y)+.05)/(min(x,y)+.05)


def _mix(a,b,t):return '#'+''.join('%02x'%math.floor(x*(1-t)+y*t+.5) for x,y in zip(_rgb(a),_rgb(b)))


def normalize_theme(value):
    """Match the local personal appearance v1 token/palette contrast contract."""
    if value is None:return None
    need(type(value) is dict and set(value)=={'schema','name','mode','palettes'} and value['schema']==THEME_SCHEMA and value['mode'] in ('system','dark','light') and type(value['palettes']) is dict and set(value['palettes'])=={'dark','light'},'Unsupported theme schema')
    palettes={}
    for mode in ('dark','light'):
        p=value['palettes'][mode]
        if p is None:palettes[mode]=None;continue
        need(type(p) is dict and set(p)==set(FIELDS) and all(type(v) is str and COLOR.fullmatch(v) for v in p.values()),'Invalid theme color token')
        p={k:p[k].lower() for k in FIELDS};surfaces=('background','sidebar','panel','surface')
        need(all(_contrast(p[k],p[s])>=4.5 for k in ('text','muted','accent') for s in surfaces),'Theme contrast below 4.5:1')
        base=('#84be9d','#e2af6c','#ed9d9b','#c0b5da') if mode=='dark' else ('#326d4a','#85571a','#a44540','#67538b')
        for original in base:
            def safe(c):return all(_contrast(c,p[s])>=4.5 for s in surfaces) and _contrast(c,_mix(p['panel'],c,.13))>=4.5
            need(any(safe(_mix(original,p['text'],i/100)) for i in range(66)),'Theme cannot preserve semantic status contrast')
        palettes[mode]=p
    return {'schema':THEME_SCHEMA,'name':_text(value['name'],40),'mode':value['mode'],'palettes':palettes}


def _proposal(org_id,expected_revision,theme,brand):
    team_access._org(org_id);need(type(expected_revision) is int and 0<=expected_revision<MAX_REVISIONS,'Exact bounded expected revision required')
    return {'schema':'agenthq.team-defaults/v1','org_id':org_id,'revision':expected_revision+1,'theme':normalize_theme(theme),'brand':normalize_brand(brand)}


def review_digest(org_id,expected_revision,theme,brand):return _sha(_proposal(org_id,expected_revision,theme,brand))


def _ready(conn):
    r=conn.execute('SELECT value FROM meta WHERE key=?',(MARKER,)).fetchone()
    exists=bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='team_branding_revisions'").fetchone())
    need((r is None and not exists) or (r is not None and r[0]=='1' and exists),'Invalid team appearance store')
    return exists


def _migrate(conn):
    if _ready(conn):return
    need(conn.in_transaction,'Caller-owned write required')
    conn.execute('''CREATE TABLE team_branding_revisions(org_id TEXT NOT NULL,revision INTEGER NOT NULL,body TEXT NOT NULL,
                   digest TEXT NOT NULL,event_id TEXT NOT NULL UNIQUE,PRIMARY KEY(org_id,revision)) WITHOUT ROWID''')
    conn.execute('''CREATE TRIGGER team_branding_no_update BEFORE UPDATE ON team_branding_revisions BEGIN SELECT RAISE(ABORT,'appearance revisions immutable'); END''')
    conn.execute('''CREATE TRIGGER team_branding_no_delete BEFORE DELETE ON team_branding_revisions BEGIN SELECT RAISE(ABORT,'appearance revisions immutable'); END''')
    conn.execute('''CREATE TRIGGER team_branding_no_replace BEFORE INSERT ON team_branding_revisions
                 WHEN EXISTS(SELECT 1 FROM team_branding_revisions WHERE org_id=NEW.org_id AND revision=NEW.revision)
                 BEGIN SELECT RAISE(ABORT,'appearance revisions immutable'); END''')
    conn.execute('INSERT INTO meta(key,value) VALUES (?,?)',(MARKER,'1'))


def _event_id(body_digest):return EVENT_PREFIX+_sha(['agenthq/team-branding-event/1',body_digest])[len(EVENT_PREFIX):]


def _current(conn,org_id):
    scope=team_access._scope(org_id);verification=audit_ledger.verify(conn,scope);stream=verification['anchor']['stream_id']
    # Count specially tagged organization appearance events and require exact
    # matching append-only revisions. A missing row is not a silent reset.
    audit_count=conn.execute('SELECT COUNT(*) FROM audit_ledger_events WHERE stream_id=? AND event_id LIKE ?',(stream,EVENT_PREFIX+'%')).fetchone()[0]
    if not _ready(conn):
        need(audit_count==0,'Missing team appearance history')
        return {'schema':'agenthq.team-defaults/v1','org_id':org_id,'revision':0,'theme':None,'brand':None,'digest':None}
    rows=conn.execute('SELECT COUNT(*),MAX(revision) FROM team_branding_revisions WHERE org_id=?',(org_id,)).fetchone()
    need(rows[0]==audit_count and (rows[1] or 0)==audit_count,'Team appearance revision history incomplete')
    if not audit_count:return {'schema':'agenthq.team-defaults/v1','org_id':org_id,'revision':0,'theme':None,'brand':None,'digest':None}
    need(audit_count<=MAX_REVISIONS,'Team appearance revision limit exceeded')
    latest=None
    # Verify the full revision-to-audit binding. Only the current payload
    # needs image re-decompression; the immutable digests cover historic bytes.
    for ordinal,row in enumerate(conn.execute('SELECT * FROM team_branding_revisions WHERE org_id=? ORDER BY revision',(org_id,)),1):
        need(len(row['body'])<=MAX_BODY_BYTES,'Stored appearance exceeds bounds')
        body=load(row['body'].encode());need(type(body) is dict and set(body)=={'schema','org_id','revision','theme','brand'} and body['schema']=='agenthq.team-defaults/v1' and body['org_id']==org_id and body['revision']==ordinal==row['revision'],'Invalid stored appearance body')
        d=_sha(body);need(row['digest']==d and row['event_id']==_event_id(d),'Stored appearance changed')
        record=conn.execute('SELECT event_json FROM audit_ledger_events WHERE stream_id=? AND event_id=?',(stream,row['event_id'])).fetchone()
        event=load(record['event_json'].encode()) if record else None
        action='settings.reset' if body['theme'] is None and body['brand'] is None else 'settings.update'
        need(event and event['target_id']==d and event['target_kind']=='settings' and event['action']==action and event['actor_role']=='admin' and event['outcome']=='committed','Team appearance audit mismatch')
        latest=body
    exact=_proposal(org_id,audit_count-1,latest['theme'],latest['brand']);need(latest==exact,'Stored appearance not canonical')
    return dict(exact,digest=_sha(exact))


def inspect(conn,credential,org_id,*,now=None):
    """Read exact organization defaults using a current local team credential."""
    with team_access._snapshot(conn):
        team_access.authorize_in_transaction(conn,credential,org_id,'org.read',now=now)
        return dict(_current(conn,org_id),shared_sync_available=False,policy_changed=False)


class BrandingRevisionConflict(ValueError):
    """The administrator must inspect and review current defaults again."""


def set_defaults_in_transaction(conn,credential,org_id,expected_revision,theme,brand,reviewed_digest,*,allow_update=False,now=None):
    """Admin authorized CAS, explicit reviewed digest, same-transaction audit.

    Callers own the transaction; no credentials in the stored revision.
    Personal appearance is never written.
    """
    team_access._require_tx(conn)
    need(allow_update is True,'Explicit local admin appearance review required')
    body=_proposal(org_id,expected_revision,theme,brand);d=_sha(body)
    need(type(reviewed_digest) is str and HEX.fullmatch(reviewed_digest) and reviewed_digest==d,'Reviewed appearance changed')
    principal=team_access.authorize_in_transaction(conn,credential,org_id,'org.read',now=now)
    need(principal['role']=='admin','Organization admin required')
    current=_current(conn,org_id)
    if current['revision']!=expected_revision:
        raise BrandingRevisionConflict('Team appearance revision changed')
    _migrate(conn);eid=_event_id(d)
    conn.execute('INSERT INTO team_branding_revisions VALUES(?,?,?,?,?)',(org_id,body['revision'],canonical(body).decode(),d,eid))
    audit_ledger.append_in_transaction(conn,team_access._scope(org_id),{'event_id':eid,'actor_id':principal['actor_id'],'actor_role':'admin',
        'action':'settings.reset' if theme is None and brand is None else 'settings.update','target_kind':'settings','target_id':d,'outcome':'committed'},occurred_at=now)
    return dict(body,digest=d,shared_sync_available=False,policy_changed=False)


def set_defaults(conn,credential,org_id,expected_revision,theme,brand,reviewed_digest,*,allow_update=False,now=None):
    with team_access._write(conn):
        return set_defaults_in_transaction(conn,credential,org_id,expected_revision,theme,brand,reviewed_digest,
                                           allow_update=allow_update,now=now)
