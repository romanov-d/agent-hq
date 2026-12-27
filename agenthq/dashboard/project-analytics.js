"use strict";
/* Display only. The scoped server report owns dates, buckets, counts and CSV. */
const HQProjectAnalytics = (() => {
  const DEFAULT = 'activity.completed_agent_seconds';
  const names = {
    [DEFAULT]: 'Agent runtime', 'activity.completed_wall_seconds': 'Elapsed runtime',
    'activity.completed_peak_concurrency': 'Peak concurrent runs', 'activity.retry_claims_in_window': 'Retried claims',
    'outcome.proof_records': 'Recorded proofs', 'outcome.proof_passed': 'Passed proofs',
    'outcome.proof_failed': 'Failed proofs', 'outcome.presently_current_human_accepted_recorded': 'Current acceptances recorded',
    'usage.native_reported.input_total.known_subset': 'Native input tokens (observed subset)',
    'usage.native_reported.output_total.known_subset': 'Native output tokens (observed subset)',
    'api_equivalent.provider_export.known_subset': 'API equivalent (provider subset)',
    'stock.active_managed_attempts': 'Active managed attempts now', 'usage.total_tokens': 'Total tokens (all sources)',
    'effectiveness.saved_hours': 'Time saved', 'effectiveness.roi': 'ROI',
  };
  const copy = {
    [DEFAULT]: 'Completed runs only. Overlapping agent time counts separately.',
    'activity.completed_wall_seconds': 'Elapsed time with at least one completed run active.',
    'api_equivalent.provider_export.known_subset': 'Token estimate at a reviewed list rate. Not a bill.',
    'outcome.presently_current_human_accepted_recorded': 'Still-current human approvals recorded during this interval.',
    'usage.total_tokens': 'Sources can overlap. They are not added together.',
    'effectiveness.saved_hours': 'No comparable human baseline.', 'effectiveness.roi':'No measured return baseline.',
  };
  const node = (tag, cls, text) => {const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e};
  const button = (label, fn, cls='btn') => {const b=node('button',cls,label);b.type='button';b.addEventListener('click',fn);return b};
  const utc = v => new Date(v*1000).toISOString().slice(0,19).replace('T',' ');
  const title = s => s.replace(/[._]/g,' ').replace(/^./,x=>x.toUpperCase());
  const name = m => names[m] || title(m);
  const value = r => r.known && r.value!=null ? String(r.value) : 'Unknown';
  const key = r => [r.scope,r.metric,r.source,r.unit].join('|');
  const unit = u => ({USD_micros:'µUSD',count:'count',seconds:'s',fraction:'ratio'}[u]||u);
  function valid(s,q) {
    return s?.schema==='agenthq.project-analytics/v1' && /^project-[0-9a-f]{24}$/.test(s.project_ref) &&
      /^[0-9a-f]{64}$/.test(s.dataset_digest) && Array.isArray(s.rows) && Array.isArray(s.buckets) &&
      typeof s.csv==='string' && s.window?.preset===q.preset && (q.preset!=='custom'||
      (s.window.start_utc===q.start_utc && s.window.requested_end_utc===q.end_utc));
  }
  function controls(page, wrap) {
    const state=page.state,q=state.analyticsPeriod||{preset:'7d'},section=node('section','pa-controls');
    const display=node('div','pa-periods');display.setAttribute('role','group');display.setAttribute('aria-label','Analytics period');
    const choose=fields=>{if(q.catalog_digest)fields.catalog_digest=q.catalog_digest;state.analyticsPeriod=fields;state.editCustom=false;page.reload({resetScroll:true})};
    for(const [p,label] of [['7d','7 days'],['30d','30 days'],['90d','90 days'],['custom','Custom']]){
      const active=p===q.preset;
      const b=button(label,()=>{
        if(p==='custom'){state.editCustom=!state.editCustom;form.hidden=!state.editCustom;if(state.editCustom)(window.HQDatePicker?HQDatePicker.focus(first):first.focus());return}
        if(!active||state.editCustom)choose({preset:p})
      },'pw-subtab'+(active?' on':''));
      b.setAttribute('aria-pressed',String(active));display.append(b);
    }
    const form=node('form','pa-dates');form.hidden=!state.editCustom;
    function date(label, val) {
      const box=node('label','pa-field',label),i=node('input');i.type='date';i.required=true;
      i.min='1970-01-01';i.max='2099-12-31';i.value=val||'';box.append(i);form.append(box);return i;
    }
    const first=date('From (UTC)',state.fromDate||(q.preset==='custom'?utc(q.start_utc).slice(0,10):'')),
      last=date('Through (UTC)',state.throughDate||(q.preset==='custom'?utc(q.end_utc-1).slice(0,10):''));
    first.oninput=()=>{state.fromDate=first.value;last.setCustomValidity('')};
    last.oninput=()=>{state.throughDate=last.value;last.setCustomValidity('')};
    const apply=node('button','btn','Apply dates');apply.type='submit';form.append(apply);
    form.onsubmit=e=>{e.preventDefault();const start=first.valueAsNumber/1000,end=last.valueAsNumber/1000+86400;
      if(!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start>=end||start>=Date.now()/1000){
        last.setCustomValidity('Select an observed interval ending on or after the start date.');last.reportValidity();return}
      choose({preset:'custom',start_utc:start,end_utc:end})};
    section.append(display,form);
    const rate=node('details','pa-rate'),summary=node('summary','','Pricing catalog');
    const pricing=node('form','pa-dates'),lab=node('label','pa-field','Reviewed catalog SHA-256'),digest=node('input');
    digest.type='text';digest.pattern='[a-f0-9]{64}';digest.maxLength=64;digest.spellcheck=false;digest.autocomplete='off';digest.value=q.catalog_digest||'';
    lab.append(digest);const use=node('button','btn','Apply catalog');use.type='submit';pricing.append(lab,use);rate.append(summary,pricing);
    pricing.onsubmit=e=>{e.preventDefault();const fields={...q};if(digest.value)fields.catalog_digest=digest.value;else delete fields.catalog_digest;
      state.analyticsPeriod=fields;page.reload({resetScroll:true})};
    section.append(rate);wrap.append(section);
  }
  function chart(container,rows) {
    if(!rows.length)return;
    const fig=node('figure','pa-figure');fig.setAttribute('aria-hidden','true');
    const plot=node('div','pa-plot');const numeric=rows.filter(r=>r.known&&r.value!=null).map(r=>Number(r.value));
    const peak=Math.max(0,...numeric);
    for(const r of rows){
      const col=node('span','pa-column'),bar=node('i','pa-bar');
      if(!r.known||r.value==null)bar.classList.add('missing');
      else if(Number(r.value)===0)bar.classList.add('zero');
      else bar.style.height=Math.min(100,100*Number(r.value)/peak)+'%';
      col.append(bar);col.title=utc(r.start_utc)+' UTC · '+value(r);plot.append(col);
    }
    const axes=node('figcaption','pa-axis');axes.append(node('span','',utc(rows[0].start_utc).slice(0,10)),
      node('span','',utc(rows[rows.length-1].end_utc).slice(0,10)));fig.append(plot,axes);container.append(fig);
  }
  function display(wrap,snapshot,selected){
    wrap.replaceChildren();const summary=snapshot.rows.find(r=>key(r)===selected);
    if(!summary)return;
    const points=summary.scope==='period'?snapshot.rows.filter(r=>r.scope==='bucket'&&r.metric===summary.metric&&r.source===summary.source&&r.unit===summary.unit):[];
    const headline=node('div','pa-result');headline.append(node('span','pw-num',value(summary)),
      node('span','muted',unit(summary.unit)+' · '+(summary.scope==='current'?'at observation':'whole period')));wrap.append(headline);
    const reason=copy[summary.metric]||(summary.note?title(summary.note):'');
    if(reason)wrap.append(node('p','muted',reason));
    if(points.some(r=>!r.known))wrap.append(node('p','pa-key muted','Dashed mark = no observation.'));
    chart(wrap,points);
    const table=node('table','pa-table');table.dataset.metric=summary.metric;
    const caption=node('caption','','Recorded values · UTC');table.append(caption);
    const head=table.createTHead().insertRow();
    for(const label of ['Interval','Value']){const h=node('th','',label);h.scope='col';head.append(h)}
    const body=table.createTBody(),partial=new Set(snapshot.buckets.filter(b=>b.partial).map(b=>b.bucket));
    for(const r of [summary,...points]){
      const tr=body.insertRow();tr.dataset.scope=r.scope;if(r.scope==='bucket')tr.dataset.bucket=r.bucket;
      const cell=node('th');cell.scope='row';
      if(r.scope==='current')cell.append(node('span','','At observation'),node('small','',utc(snapshot.observed_at)));
      else{cell.append(node('span','',r.scope==='period'?'Whole period':partial.has(r.bucket)?'Partial interval':'Interval'),
        node('small','',utc(r.start_utc)+' → '+utc(r.end_utc)));}
      tr.append(cell,node('td','',value(r)));
    }
    wrap.append(table);
  }
  function view(page) {
    const wrap=node('section','pw-panel pa-panel');wrap.append(node('h2','','Project analytics'));controls(page,wrap);
    const s=page.analytics;
    if(!s||page.analyticsError){const msg=node('p','pw-empty','Report unavailable. Check the period or reviewed catalog, then refresh.');msg.setAttribute('role','status');wrap.append(msg);return wrap}
    wrap.dataset.snapshot=s.dataset_digest;
    const summaryRows=s.rows.filter(r=>r.scope==='period'||r.scope==='current');
    const ordering=Object.keys(names);
    const rank=r=>{const i=ordering.indexOf(r.metric);return i<0?ordering.length:i};
    summaryRows.sort((a,b)=>rank(a)-rank(b)||a.metric.localeCompare(b.metric));
    const state=page.state;
    if(!summaryRows.some(r=>key(r)===state.analyticsSeries))state.analyticsSeries=key(summaryRows[0]);
    const actions=node('div','pa-series'),field=node('label','pa-field','Metric'),select=node('select');select.id='pa-series';select.dataset.hqPicker='';select.dataset.hqSearch='';select.dataset.hqLabel='Metric';
    for(const r of summaryRows)select.add(new Option(name(r.metric),key(r)));
    select.value=state.analyticsSeries;field.append(select);
    const result=node('div','pa-detail');
    select.onchange=()=>{state.analyticsSeries=select.value;display(result,s,select.value)};
    const download=button('Export CSV',()=>{
      if(!page.live(page.turn)||page.analytics!==s||wrap.dataset.snapshot!==s.dataset_digest)return;
      const url=URL.createObjectURL(new Blob([s.csv],{type:'text/csv;charset=utf-8'}));
      const a=node('a');a.href=url;a.download='project-analytics-'+s.dataset_digest.slice(0,12)+'.csv';
      document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
    });
    actions.append(field,download);wrap.append(actions,node('p','pa-range muted',utc(s.window.start_utc)+' to '+utc(s.window.end_utc)+' UTC'+(s.window.future_end_clipped?' · clipped to observation':'')),result);
    display(result,s,state.analyticsSeries);return wrap;
  }
  return Object.freeze({valid,view});
})();
