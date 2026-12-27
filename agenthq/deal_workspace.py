"""Explicit local deal-to-project links, reusing existing deals/payments."""
from datetime import datetime
import math
import re
from . import core, project_picker
from .workbench import Conflict


def _scope(conn,pid,token):
    if pid is None:
        if token is not None:raise ValueError('An unlinked lead must not have a project token')
    else:
        project_picker.require_scope(conn,pid,token)


def _text(value,field,limit,required=False):
    if not isinstance(value,str) or len(value)>limit or '\0' in value or required and not value.strip():
        raise ValueError('Invalid '+field)
    return value.strip()


def add(conn,payload):
    allowed={'action','client','amount','title','stage','project_id','project_token','currency','next_action','next_at'}
    if not {'action','client'}<=set(payload)<=allowed:raise ValueError('Unexpected deal fields')
    client=_text(payload['client'],'client',200,True)
    title=_text(payload.get('title',''),'description',500)
    next_step=_text(payload.get('next_action',''),'next step',500)
    currency=_text(payload.get('currency','USD'),'currency',5,True).upper()
    if not re.fullmatch(r'[A-Z]{3,5}',currency):raise ValueError('Use a currency code (e.g. USD, EUR)')
    amount=payload.get('amount',0)
    try:
        if type(amount) is bool:raise ValueError()
        amount=float(amount)
    except (TypeError,ValueError,OverflowError):
        raise ValueError('Invalid deal amount') from None
    if not math.isfinite(amount) or not 0<=amount<=1e15:raise ValueError('Invalid deal amount')
    due=payload.get('next_at') or None
    if due is not None:
        try:
            if datetime.strptime(due,'%Y-%m-%d').strftime('%Y-%m-%d')!=due:raise ValueError()
        except (TypeError,ValueError):raise ValueError('Invalid follow-up date') from None
    stage=payload.get('stage','lead')
    if stage not in core.DEAL_STAGES:raise ValueError('Unknown deal stage')
    pid,token=payload.get('project_id'),payload.get('project_token')
    conn.execute('BEGIN IMMEDIATE')
    try:
        _scope(conn,pid,token)
        return {'id':core.add_deal(conn,client,amount,title,stage,pid,currency,next_step,due)}
    except BaseException:
        conn.rollback();raise


def link(conn,payload):
    if set(payload)!={'action','id','source_project_id','source_project_token','project_id','project_token'}:
        raise ValueError('Expected exact source and destination project registrations')
    did=payload['id'];source=payload['source_project_id'];target=payload['project_id']
    if type(did) is not int or not 0<did<2**63 or (source is not None and (type(source) is not int or not 0<source<2**63)):
        raise ValueError('Invalid deal identity')
    conn.execute('BEGIN IMMEDIATE')
    try:
        old=conn.execute('SELECT project_id FROM deals WHERE id=?',(did,)).fetchone()
        if old is None or old[0]!=source:raise Conflict('Deal association changed. Refresh and retry.')
        _scope(conn,source,payload['source_project_token']);_scope(conn,target,payload['project_token'])
        if source!=target:core.set_deal(conn,did,project_id=target)
        else:conn.rollback()
        return {'id':did,'project_id':target}
    except BaseException:
        conn.rollback();raise


def _money_rows(rows):
    result=[]
    for row in rows:
        currency=str(row['currency'] or 'UNSPECIFIED').strip().upper() or 'UNSPECIFIED'
        amount=row['amount']
        if type(amount) not in (int,float) or not math.isfinite(amount):
            amount=None
        result.append({'currency':currency[:32],'amount':amount})
    return result


def project_summary(conn,pid,token):
    """Caller-owned scoped read snapshot; include no other project's rows."""
    project_picker.require_scope(conn,pid,token)
    count=conn.execute('SELECT COUNT(*) FROM deals WHERE project_id=?',(pid,)).fetchone()[0]
    results=[]
    for row in conn.execute('''SELECT id,client,title,stage,amount,currency FROM deals
                               WHERE project_id=? ORDER BY updated_at DESC,id DESC LIMIT 30''',(pid,)):
        d=dict(row)
        d['client']=str(d['client'] or '')[:200];d['title']=str(d['title'] or '')[:200]
        d.update(_money_rows([row])[0]);d['stage']=d['stage'] if d['stage'] in core.DEAL_STAGES else 'unknown'
        d['payments']=_money_rows(conn.execute("""SELECT UPPER(TRIM(COALESCE(currency,''))) AS currency,
                      sum(amount) AS amount FROM payments WHERE deal_id=? GROUP BY 1 ORDER BY 1""",(d['id'],)))
        results.append(d)
    totals=_money_rows(conn.execute("""SELECT UPPER(TRIM(COALESCE(p.currency,''))) AS currency,sum(p.amount) AS amount
               FROM payments p JOIN deals d ON d.id=p.deal_id WHERE d.project_id=? GROUP BY 1 ORDER BY 1""",(pid,)))
    return {'count':count,'items':results,'payments':totals,'more':count>len(results)}
