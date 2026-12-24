/* ---------- local system inventory ---------- */
let agentFilter = 'codex', sysAgentProject = '', jk = '', sysJournalProject = '';
let sysSkillName = '', sysCrashChoice = -1, sysToolFilter = 'all';
const sysArr = v => Array.isArray(v) ? v : [];
const sysCatalog = () => S?.capabilities || {};
const sysI = (name, size=20) => typeof icon === 'function' ? icon(name, size) : '';
const sysProject = id => (sysArr(S?.projects).find(p => String(p.id) === String(id)) || {}).name || 'Unassigned';
const sysTag = (tone, label) => `<span class="sys-tag ${tone === 'good' ? 'good' : tone === 'bad' ? 'bad' : tone === 'warn' ? 'warn' : tone === 'accent' ? 'accent' : 'neutral'}">${esc(label)}</span>`;
const sysNav = (label, destination) => `<button class="sys-link" data-view="${esc(destination)}">${esc(label)}${sysI('arrow-right',16)}</button>`;
function sysHead(group, title, description, aside='') {
  return `<div class="sys-head"><div><h1>${esc(title)}</h1><p>${esc(description)}</p></div>${aside}</div>`;
}
function sysEmpty(title, text, glyph='notebook') {
  return `<div class="sys-empty">${sysI(glyph,28)}<strong>${esc(title)}</strong><p>${esc(text)}</p></div>`;
}
function sysSection(title, note='') { return `<div class="sys-section-head"><h2>${esc(title)}</h2>${note ? `<span>${esc(note)}</span>` : ''}</div>`; }
function sysCode(code, title='Terminal') {
  return `<div class="sys-code"><div class="sys-code-top"><span>${esc(title)}</span><button type="button" class="sys-copy" data-system-copy aria-label="Copy text">Copy</button></div><pre><code>${esc(code)}</code></pre></div>`;
}
function sysMetric(label, count, desc, tone='') {
  return `<div class="sys-metric ${tone}"><span>${esc(label)}</span><strong>${esc(count)}</strong>${desc ? `<small>${esc(desc)}</small>` : ''}</div>`;
}
function sysTab(key, value, label, active) {
  return `<button type="button" class="${active ? 'on' : ''}" data-${key}="${esc(value)}" aria-pressed="${active ? 'true' : 'false'}">${esc(label)}</button>`;
}
function sysFilterProject(selectId, records, current) {
  const ids = [...new Set(records.map(e => e.project_id).filter(x=>x!=null).map(String))];
  if (!ids.length) return '';
  return `<label class="sys-filter-label" for="${esc(selectId)}"><span>Project</span><select id="${esc(selectId)}"><option value="">All projects</option>${ids.map(id=>`<option value="${esc(id)}" ${current===id?'selected':''}>${esc(sysProject(id))}</option>`).join('')}</select></label>`;
}
const sysDuration = row => {
  if (!row.ended_at) return '—';
  const begin = Date.parse(String(row.started_at||'').replace(' ','T')), end = Date.parse(String(row.ended_at||'').replace(' ','T'));
  if (!Number.isFinite(begin) || !Number.isFinite(end) || end < begin) return '—';
  const m=(end-begin)/60000;
  return m < 1 ? '< 1 min' : m < 60 ? `${Math.round(m)} min` : `${(m/60).toFixed(1)} h`;
};

/* A session is a stored record, not a live process measurement. */
function Agents() {
  const all = sysArr(S.sessions), codex = all.filter(s=>s.provider==='codex'), history = all.filter(s=>s.provider!=='codex');
  const openCount=codex.filter(s=>!s.ended_at).length;
  if (!history.length && agentFilter==='imported') agentFilter='codex';
  const selected=agentFilter==='imported'?history:codex;
  if (sysAgentProject && !selected.some(r=>String(r.project_id)===sysAgentProject))sysAgentProject='';
  const records = selected.filter(s=>!sysAgentProject||String(s.project_id)===sysAgentProject);
  return `<section class="sys-page sys-agents">${sysHead('Workspace / Activity','Agents','Session history recorded by Agent HQ. A session without an end event is not evidence that a worker is running.',sysNav('Inspect missions','Missions'))}
    <div class="sys-metrics">${sysMetric('Codex records',codex.length,'Stored session history')}${sysMetric('Open records',openCount,'No end event','accent')}${sysMetric('Closed records',codex.length-openCount,'End event recorded')}${sysMetric('Imported records',history.length,'Historical, not live')}</div>
    <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Session ledger</h2><p>Latest local records, up to 200 from the dashboard state. No model access, liveness or billing inferred.</p></div>${sysFilterProject('sys-agent-project',selected,sysAgentProject)}</div>
      <div class="sys-tabs">${sysTab('agent-filter','codex',`Codex · ${codex.length}`,agentFilter==='codex')}${history.length?sysTab('agent-filter','imported',`Imported · ${history.length}`,agentFilter==='imported'):''}</div>
      ${records.length ? `<div class="sys-table-wrap"><table class="sys-table sys-sessions"><thead><tr><th>Project</th><th>Source</th><th>Started</th><th>Record</th><th class="sys-right">Duration</th></tr></thead><tbody>${records.map(s=>`<tr><td><div class="sys-line-title">${sysI('folder',18)}<strong>${esc(sysProject(s.project_id))}</strong></div></td><td>${sysTag(s.provider==='codex'?'accent':'neutral',s.provider==='codex'?'Codex':'Imported')}</td><td class="sys-sub">${esc(ago(s.started_at)||'Unknown')}</td><td>${sysTag(s.ended_at?'neutral':'accent',s.ended_at?'Closed':'Open record')}</td><td class="sys-right sys-mono">${esc(sysDuration(s))}</td></tr>`).join('')}</tbody></table></div>` : sysEmpty('No session records yet','Connect Codex and enable its reviewed hooks, then start a local session.','robot')}
    </div><div class="sys-footnote">${sysI('warning',16)} Workers and lease state are shown separately in Missions. Open history rows cannot establish whether a process is active.</div></section>`;
}

/* ---------- journal ---------- */
function Journal(){
  const all=sysArr(S.entries), filters=[['','All'],['result','Results'],['decision','Decisions'],['blocker','Blockers'],['note','Notes']];
  if(sysJournalProject&&!all.some(e=>String(e.project_id)===sysJournalProject))sysJournalProject='';
  const projectEntries=all.filter(e=>!sysJournalProject||String(e.project_id)===sysJournalProject), records=projectEntries.filter(e=>!jk||e.kind===jk);
  const kinds={result:['good','Result','check'],decision:['accent','Decision','target'],blocker:['bad','Blocker','warning'],note:['neutral','Note','notebook']};
  return `<section class="sys-page sys-journal">${sysHead('Workspace / Memory','Journal','A durable record of decisions, blockers, notes and completed work. Result entries update the project briefing.',sysNav('Browse projects','Projects'))}
    <div class="sys-metrics">${sysMetric('Records',all.length,'Recent entries')}${sysMetric('Results',all.filter(e=>e.kind==='result').length,'Recorded outcomes','accent')}${sysMetric('Decisions',all.filter(e=>e.kind==='decision').length,'Recorded choices')}${sysMetric('Blockers',all.filter(e=>e.kind==='blocker').length,'Recorded, not necessarily unresolved')}</div>
    <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Activity log</h2><p>Showing ${records.length} of ${all.length} recent entries.</p></div>${sysFilterProject('sys-journal-project',all,sysJournalProject)}</div>
      <div class="sys-tabs">${filters.map(([k,n])=>sysTab('journal-filter',k,`${n} · ${projectEntries.filter(e=>!k||e.kind===k).length}`,jk===k)).join('')}</div>
      ${records.length?`<div class="sys-timeline">${records.map(e=>{const [tone,name,glyph]=kinds[e.kind]||['neutral','Entry','notebook'];const text=String(e.text||'');return `<article class="sys-entry"><div class="sys-timeline-icon">${sysI(glyph,20)}</div><div class="sys-entry-content"><div class="sys-entry-meta">${sysTag(tone,name)}<span>${esc(sysProject(e.project_id))}</span><span>${esc(e.actor||'Unknown actor')}</span><time>${esc(ago(e.ts)||'Unknown time')}</time></div>${text.length>320?`<details class="sys-log-detail"><summary>${esc(text.slice(0,320))}… <span>Read full entry</span></summary><p>${esc(text)}</p></details>`:`<p>${esc(text)}</p>`}</div></article>`}).join('')}</div>`:sysEmpty('No entries match','Choose a different filter, or record a result, decision, blocker or note using the local project tools.')}
    </div></section>`;
}

/* ---------- capabilities: three strata, then the actual interface catalog ---------- */
const sysHookNotes = {SessionStart:'Registers or resumes the project and supplies a briefing.',UserPromptSubmit:'Supplies project, session and turn context.',PostToolUse:'Records deduplicated event metadata, not content.',Stop:'Reminds after observed activity without a matching result.',SessionEnd:'Closes the session and clears turn-event metadata.'};
function sysCapability(iconName,title,desc,destination,label){return `<div class="sys-map-item"><span class="sys-icon-bg">${sysI(iconName,22)}</span><div><h3>${esc(title)}</h3><p>${esc(desc)}</p></div>${destination?sysNav(label||'Inspect',destination):''}</div>`;}
function Capabilities(){
  const cap=sysCatalog(), tools=sysArr(cap.tools), skills=sysArr(cap.skills), hooks=sysArr(cap.hooks);
  const kinds=[['all','All',tools],['mission','Mission tools',tools.filter(t=>String(t.name).startsWith('mission_'))],['project','Project tools',tools.filter(t=>!String(t.name).startsWith('mission_'))]];
  const chosen=kinds.find(([k])=>k===sysToolFilter)||kinds[0];
  return `<section class="sys-page sys-capabilities">${sysHead('System / Architecture','Capabilities','How the local runtime, verification, and bundled tool definitions fit together.',cap.version?sysTag('accent',`Version ${cap.version}`):sysTag('neutral','Version unavailable'))}
    <div class="sys-architecture"><div class="sys-arch-main"><div class="sys-arch-title"><div class="sys-kicker">Execution architecture</div><h2>The local control plane</h2><p>Three layers connect discrete agent work, persistent state and measured evidence.</p></div>
      <div class="sys-layer"><div class="sys-layer-label"><b>01</b><span>Coordinate</span></div><div class="sys-layer-items">${sysCapability('folder','Projects & tasks','Project briefing, atomic task claims, due dates and reviews.','Projects','Projects')}${sysCapability('notebook','Persistent memory','SQLite journal and results retained across sessions.','Journal','Journal')}</div></div>
      <div class="sys-layer"><div class="sys-layer-label"><b>02</b><span>Execute</span></div><div class="sys-layer-items">${sysCapability('target','Mission runtime','Pinned Git bases, dependency-aware worktrees, bounded concurrency and checkpoints.','Missions','Missions')}${sysCapability('robot','Session records','Hook events and local history, not a live process detector.','Agents','Agents')}</div></div>
      <div class="sys-layer"><div class="sys-layer-label"><b>03</b><span>Verify</span></div><div class="sys-layer-items">${sysCapability('shield-check','Exact-commit checks','Local Python, Node and Git checks. Execution requires authorization.','Missions','Evidence')}${sysCapability('bug','Crash Lab','Rehearse API changes against downstream revisions and compare actual results.','Crash Lab','Crash Lab')}${sysCapability('shield-check','Security Gate','Inspect recorded local scanner evidence at exact Git revisions and review unverified checks.','Security Gate','Security Gate')}${sysCapability('check','Visual Proof','Observe before-and-after browser checks, accessibility and optional exact pixel comparisons.','Visual Proof','Visual Proof')}</div></div>
    </div><aside class="sys-arch-side"><div class="sys-kicker">Runtime boundary</div><h2>Integration surfaces</h2><p>Local CLI starts and verifies work. MCP and hooks expose the defined project workflow.</p><div class="sys-interface"><span>CLI</span><strong>Local operator</strong><small>Mission launches and checks are explicit opt-ins.</small></div><div class="sys-interface"><span>MCP</span><strong>${esc(tools.length)} tool definitions</strong><small>Project and mission metadata tools, not arbitrary remote execution.</small></div><div class="sys-interface"><span>Hooks</span><strong>${esc(hooks.length)} event definitions</strong><small>Bundled lifecycle events; actual invocation depends on trusted setup.</small></div><div class="sys-interface"><span>Skills</span><strong>${esc(skills.length)} bundled</strong><small>Workflow guidance; not evidence of enabled permissions.</small></div>${sysNav('Review access','Access')}${sysNav('Browse skills','Skills')}</aside></div>
    <div class="sys-sheet sys-registry"><div class="sys-sheet-head"><div><h2>MCP tool registry</h2><p>Definitions exposed by this build. Listing a definition does not prove a running connection.</p></div>${sysTag('neutral',`${tools.length} definitions`)}</div>
      <div class="sys-tabs">${kinds.map(([key,label,items])=>sysTab('tool-filter',key,`${label} · ${items.length}`,chosen[0]===key)).join('')}</div>
      ${chosen[2].length?`<div class="sys-tool-list">${chosen[2].map(t=>`<details class="sys-tool"><summary><span class="sys-tool-mark">${sysI(String(t.name).startsWith('mission_')?'target':'list-checks',18)}</span><div><code>${esc(t.name)}</code><small>${esc(String(t.name).startsWith('mission_')?'Mission workflow':'Project workflow')}</small></div>${sysI('caret-down',16)}</summary><div class="sys-tool-detail"><p>${esc(t.description||'No description exported.')}</p><small>Use through the configured Agent HQ MCP server; browser execution is not provided here.</small></div></details>`).join('')}</div>`:sysEmpty('No tool definitions available','The local catalog could not provide this interface list.','squares-four')}</div>
    <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Lifecycle hooks</h2><p>Installed or enabled status cannot be established from the catalog alone.</p></div>${sysTag('neutral',`${hooks.length} definitions`)}</div>${hooks.length?`<div class="sys-hook-list">${hooks.map(name=>`<div><span class="sys-icon-bg">${sysI('clock',18)}</span><code>${esc(name)}</code><p>${esc(sysHookNotes[name]||'Bundled lifecycle event.')}</p>${sysTag('neutral','Bundled')}</div>`).join('')}</div>`:sysEmpty('No hook definitions available','Check the packaged installation or run doctor.','clock')}</div></section>`;
}

/* ---------- skills ---------- */
const sysSkillUses={
  'agent-hq':'Coordinate work before starting: load the briefing, record tasks, and log handoff results.',
  'crash-lab':'Rehearse a breaking release against pinned producer and downstream consumer revisions.',
  'debug-loop':'Reproduce, isolate, repair and verify a defect with a structured debugging loop.',
  'review-before-done':'Review the actual change and its checks before saying work is complete.',
  'security-pass':'Inspect permission boundaries, secrets and external inputs for risky changes.',
  'ship-checklist':'Check build, validation and release prerequisites before shipping.',
  'spec-first':'Clarify expected behavior and acceptance criteria before implementation.',
  'ui-design':'Use a coherent design system, accessible states and responsive visual checks.'
};
function sysInline(text){return esc(text).replace(/`([^`]+)`/g,'<code>$1</code>').replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');}
function sysSkillContent(markdown){
  let lines=String(markdown||'').split(/\r?\n/);if(lines[0]==='---'){const end=lines.indexOf('---',1);if(end>0)lines=lines.slice(end+1)}
  const blocks=[];let paragraph=[],list=[],listType='',code=null;
  const flushP=()=>{if(paragraph.length){blocks.push(`<p>${sysInline(paragraph.join(' '))}</p>`);paragraph=[]}};
  const flushL=()=>{if(list.length){blocks.push(`<${listType}>${list.map(v=>`<li>${sysInline(v)}</li>`).join('')}</${listType}>`);list=[];listType=''}};
  for(const raw of lines){const line=raw.trim();if(line.startsWith('```')){if(code!==null){blocks.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);code=null}else{flushP();flushL();code=[]}continue}if(code!==null){code.push(raw);continue}
    if(!line){flushP();flushL();continue}if(list.length&&/^\s{2,}\S/.test(raw)&&!line.match(/^(?:[-*]|\d+\.)\s+/)){list[list.length-1]+=' '+line;continue}const heading=line.match(/^(#{1,6})\s+(.+)$/);if(heading){flushP();flushL();blocks.push(`<h${Math.min(4,heading[1].length+1)}>${sysInline(heading[2])}</h${Math.min(4,heading[1].length+1)}>`);continue}
    const item=line.match(/^(?:[-*]|\d+\.)\s+(.+)$/);if(item){flushP();const type=/^\d/.test(line)?'ol':'ul';if(listType&&listType!==type)flushL();listType=type;list.push(item[1]);continue}flushL();paragraph.push(line)}
  if(code!==null)blocks.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);flushP();flushL();return blocks.join('');
}
function Skills(){
  const skills=sysArr(sysCatalog().skills);if(!skills.some(s=>s.name===sysSkillName))sysSkillName=skills[0]?.name||'';const selection=skills.find(s=>s.name===sysSkillName);
  return `<section class="sys-page sys-skills">${sysHead('System / Workflow guidance','Skills','Explore the bundled workflow instructions. Reading a skill here does not activate it or grant permissions.',sysTag('accent',`${skills.length} bundled`))}
    ${skills.length?`<div class="sys-skill-layout"><aside class="sys-sheet sys-skill-list" id="sys-skill-list"><div class="sys-sheet-head"><div><h2>Skill library</h2><p>Choose a workflow</p></div></div><div class="sys-skill-buttons">${skills.map((item,index)=>`<button class="sys-skill-button ${item.name===sysSkillName?'on':''}" data-system-skill="${esc(item.name)}" aria-pressed="${item.name===sysSkillName?'true':'false'}"><span class="sys-skill-index">${String(index+1).padStart(2,'0')}</span><span class="sys-skill-overview"><strong>${esc(item.name)}</strong><small>${esc(sysSkillUses[item.name]||item.description||'Bundled workflow')}</small></span>${sysI('arrow-right',16)}</button>`).join('')}</div></aside>
    <article class="sys-sheet sys-skill-detail" id="sys-skill-detail"><button type="button" class="sys-skill-return sys-link" data-system-back-skills>All skills</button><div class="sys-skill-intro"><span class="sys-icon-bg large">${sysI('list-checks',26)}</span>${sysTag('neutral','Bundled definition')}</div><div class="sys-kicker">Workflow reference</div><h2 tabindex="-1">${esc(selection.name)}</h2><p class="sys-read-desc">${esc(selection.description||'No description available.')}</p><div class="sys-use"><strong>When to use it</strong><p>${esc(sysSkillUses[selection.name]||selection.description||'Use it for the documented workflow.')}</p></div>${selection.content?`<div class="sys-skill-content">${sysSkillContent(selection.content)}</div>`:`<div class="sys-footnote">${sysI('notebook',16)} The catalog exposes the bundled name and description. Read the packaged skill in your Agent HQ checkout for its full instructions.</div>`}<div class="sys-note">${sysI('shield-check',18)} <p>These are shipped guidance files. Whether Codex has loaded or followed a skill in a particular session is not verified by Agent HQ.</p></div></article></div>`:sysEmpty('Skill catalog not available','The local API did not return bundled skill definitions. Verify the installation with doctor.','books')}
    <div class="sys-sheet sys-setup-inline"><div><h2>Use skills in Codex</h2><p>Install the local integration, review its hooks, and use the relevant bundled instructions in your workspace. Plugin and managed installation are alternatives.</p>${sysNav('Installation and access','Access')}</div>${sysCode('bin/agent-hq doctor','Verify local setup')}</div></section>`;
}

/* ---------- access and configuration ---------- */
function sysAccessStatus(value, evidence=false){if(value===true)return sysTag(evidence?'accent':'good',evidence?'Configured evidence':'Detected locally');if(value===false)return sysTag('warn',evidence?'No receipt detected':'Not detected');return sysTag('neutral','Not verified');}
function sysAccessRow(iconName,title,desc,badge){return `<div class="sys-access-row"><span class="sys-icon-bg">${sysI(iconName,20)}</span><div><h3>${esc(title)}</h3><p>${esc(desc)}</p></div>${badge}</div>`;}
function Access(){
  const checks=sysCatalog().checks||{};
  return `<section class="sys-page sys-access">${sysHead('System / Trust boundary','Access','Local availability and configuration evidence. Authentication, permissions, model calls and billing are not tested here.',sysTag('neutral','Local diagnostics'))}
    <div class="sys-access-layout"><div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Local runtime</h2><p>Checks returned by the Agent HQ server.</p></div></div>${sysAccessRow('check','Python 3.8+','Supported interpreter detected on the server.',sysAccessStatus(checks.python))}${sysAccessRow('folder','Git executable','Required for isolated commit snapshots and worktrees.',sysAccessStatus(checks.git))}${sysAccessRow('notebook','SQLite database','The local database used by this dashboard.',sysAccessStatus(checks.db))}${sysAccessRow('robot','Codex CLI','Checks the local server PATH only. The desktop app may be installed separately; authentication and model access remain unverified.',checks.codex_cli===true?sysTag('good','On server PATH'):checks.codex_cli===false?sysTag('warn','Not found on server PATH'):sysTag('neutral','Not verified'))}${sysAccessRow('shield-check','Managed installation receipt','Presence is local configuration evidence; plugin/manual installations may not create a receipt.',sysAccessStatus(checks.managed_receipt,true))}${sysAccessRow('target','Model access & quota','No sign-in, model execution or quota probe is sent.',sysTag('neutral','Not verified'))}${sysAccessRow('squares-four','MCP connection & hook trust','Run doctor and inspect Codex hooks manually. A package definition does not prove the integration is enabled.',sysTag('neutral','Not verified'))}</div>
      <aside class="sys-sheet sys-access-side"><div class="sys-kicker">Access policy</div><h2>Local by design</h2><p>HQ is a local integration, not an external account manager. It does not expose a Google or GitHub connector, OAuth setup, subscription status or credential dashboard.</p>${sysAccessRow('shield-check','Google / GitHub connectors','No remote account management is provided here.',sysTag('neutral','Not supported'))}${sysAccessRow('warning','Host execution','Operator authorizes trusted checks in the CLI; Git isolation is not an OS sandbox.',sysTag('neutral','Explicit opt-in'))}<div class="sys-note">${sysI('warning',18)}<p>Do not expose the dashboard publicly or place secrets in the local journal or Crash Lab reports. Codex access remains separately controlled.</p></div></aside></div>
    ${sysOptionalInventory()}
    <div class="sys-sheet sys-setup"><div class="sys-sheet-head"><div><h2>Connect and verify</h2><p>Commands are copied for you to review and run in your terminal; the browser never executes them.</p></div></div><div class="sys-setup-grid"><div><div class="sys-step-no">01</div><h3>Managed setup</h3><p>From a trusted Agent HQ checkout after separately installing and authenticating Codex.</p>${sysCode('bin/agent-hq install\nbin/agent-hq doctor','Terminal')}</div><div><div class="sys-step-no">02</div><h3>Check hook trust</h3><p>Restart Codex, inspect its hooks, and authorize only the setup you intend. Doctor checks the local MCP handshake, not model access.</p>${sysCode('/hooks','Inside Codex')}</div><div><div class="sys-step-no">Alternative</div><h3>Plugin installation</h3><p>Choose managed install or the plugin, not both. Requires a Codex CLI supporting local marketplaces.</p>${sysCode('codex plugin marketplace add "$PWD"\ncodex plugin add agent-hq@agent-hq-local','Terminal')}</div></div></div></section>`;
}

/* ---------- Crash Lab: checked-in evidence, never a live execution surface ---------- */
const sysExampleDigest='398a6c16dd3ba6bdd1284e5470fc677db013bb00a2ab1453d29784fac39828f9';
const sysCaseValue=v=>{try { return JSON.stringify(v??null,null,2); } catch(_){return 'Unavailable';}};
const sysVerdict=status=>status==='pass'?sysTag('good','Pass'):status==='mismatch'?sysTag('bad','Mismatch'):status==='error'?sysTag('warn','Error'):sysTag('neutral','Not recorded');
function sysSha(sha){return typeof sha==='string'&&/^[a-f0-9]{40,64}$/.test(sha)?sha:'';}
function sysRevision(report, side, variant){const known=report.manifest_sha256===sysExampleDigest;if(!known)return String(variant||'Unknown');let tags=side==='producer'?{base:'2.0.1',head:'2.1.0'}:{base:'2.11.3',head:'3.1.6'};return tags[variant]||String(variant||'Unknown');}
function sysSameCase(a,b){return !!a&&!!b&&a.id===b.id&&sysCaseValue(a.input)===sysCaseValue(b.input)&&sysCaseValue(a.expected)===sysCaseValue(b.expected);}
function CrashLab(){
 const lab=sysCatalog().crash_lab||{}, report=lab.available?lab.report:null, checks=sysArr(report?.producer_checks), rows=sysArr(report?.rows);
 const count=s=>rows.filter(r=>r.status===s).length, historical=report?.manifest_sha256===sysExampleDigest;
 const uniqueRows=[...new Map(rows.map(r=>[`${r.consumer}\u0000${r.consumer_variant}`,r])).values()];
 const variants=[...new Set(checks.map(c=>c.variant).concat(rows.map(r=>r.producer_variant)))];
 let choice=sysCrashChoice>=0&&sysCrashChoice<rows.length?sysCrashChoice:rows.findIndex(r=>r.status==='mismatch');if(choice<0&&rows.length)choice=0;
 const chosen=rows[choice], cases=sysArr(chosen?.cases), failing=chosen?.counterexample||cases.find(c=>c.status==='mismatch')||cases[0];
 const remedies=chosen?.status==='mismatch'&&failing?rows.filter(r=>r.consumer===chosen.consumer&&r.status==='pass'&&((r.producer_variant===chosen.producer_variant)!==(r.consumer_variant===chosen.consumer_variant))&&sysArr(r.cases).some(c=>c.status==='pass'&&sysSameCase(c,failing))):[];
 return `<section class="sys-page sys-crash-lab">${sysHead('System / Compatibility','Crash Lab','Inspect a recorded cross-version release rehearsal. No code runs from this dashboard.',sysTag('accent','Recorded example'))}
    ${rows.length?`<div class="sys-crash-hero"><div class="sys-kicker">${historical?'Historical case / Pallets issue #1596':'Checked-in case'}</div><h2>${esc(report.title||'Compatibility evidence')}</h2><p>${historical?'MarkupSafe 2.1.0 removes a symbol used by older Jinja. The producer’s own escape smoke check passes; the mixed-version consumer fails.':'Compare the independently recorded inputs and outputs on exact producer and consumer revisions.'} This is bundled evidence, not the result of a current run.</p>${historical?'<a class="sys-external" href="https://github.com/pallets/jinja/issues/1596" target="_blank" rel="noopener noreferrer">Published upstream issue '+sysI('arrow-right',16)+'</a>':''}</div>
      <div class="sys-metrics">${sysMetric('Comparisons',rows.length,'Recorded combinations')}${sysMetric('Passed',count('pass'),'Declared contract','good')}${sysMetric('Mismatches',count('mismatch'),'Observed output differs','bad')}${sysMetric('Errors',count('error'),'Execution failures','warn')}</div>
      <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Compatibility matrix</h2><p>Inspect a cell for its pinned revisions and measured case. Values describe a narrow recorded contract.</p></div>${sysTag('neutral','Not live')}</div><div class="sys-matrix-wrap"><table class="sys-matrix ${variants.length>2?'wide':''}"><thead><tr><th>Consumer ↓<br><span>Producer →</span></th>${variants.map(v=>{const c=checks.find(x=>x.variant===v);return `<th><strong>${esc(historical?'MarkupSafe ':'')}${esc(sysRevision(report,'producer',v))}</strong><small>${esc(v)}</small>${c?`<div class="sys-smoke">Smoke ${sysVerdict(c.status)}</div>`:'<small>No smoke result</small>'}</th>`;}).join('')}</tr></thead><tbody>${uniqueRows.map(r=>`<tr><th><strong>${esc(historical?'Jinja':r.consumer)} ${esc(sysRevision(report,'consumer',r.consumer_variant))}</strong><small>${esc(r.consumer_variant)}</small><code>${esc(sysSha(r.consumer_sha).slice(0,12))}</code></th>${variants.map(v=>{const idx=rows.findIndex(a=>a.consumer===r.consumer&&a.consumer_variant===r.consumer_variant&&a.producer_variant===v);const x=rows[idx];return `<td>${x?`<button type="button" data-crash-index="${idx}" aria-pressed="${idx===choice?'true':'false'}" class="sys-matrix-cell ${x.status==='pass'?'pass':x.status==='mismatch'?'mismatch':x.status==='error'?'error':''} ${idx===choice?'selected':''}">${sysVerdict(x.status)}<span>${sysArr(x.cases).filter(c=>c.status==='pass').length}/${sysArr(x.cases).length} cases passed</span>${sysI('arrow-right',16)}</button>`:'<span class="sys-sub">Not recorded</span>'}</td>`}).join('')}</tr>`).join('')}</tbody></table></div></div>
      ${chosen?`<div class="sys-sheet sys-run-detail"><div class="sys-sheet-head"><div><div class="sys-kicker">Selected comparison</div><h2>${esc(sysRevision(report,'producer',chosen.producer_variant))} × ${esc(sysRevision(report,'consumer',chosen.consumer_variant))}</h2><p>${esc(failing?.id||'No case')} · ${esc(chosen.consumer)}</p></div>${sysVerdict(chosen.status)}</div><div class="sys-sha-grid"><div><span>Producer commit</span><code>${esc(sysSha(chosen.producer_sha)||'Unavailable')}</code></div><div><span>Consumer commit</span><code>${esc(sysSha(chosen.consumer_sha)||'Unavailable')}</code></div></div>${failing?`<div class="sys-output-grid"><div>${sysCode(sysCaseValue(failing.input),'Input')}</div><div>${sysCode(sysCaseValue(failing.expected),'Expected output')}</div><div>${sysCode(sysCaseValue(failing.actual),'Recorded actual output')}</div></div>`:''}${remedies.length?`<div class="sys-remedies"><h3>Measured alternate revisions</h3>${remedies.map(r=>`<div><span class="sys-icon-bg">${sysI('check',20)}</span><p><strong>${r.producer_variant===chosen.producer_variant?'Consumer change':'Producer change'}</strong><br>${esc(sysRevision(report,'producer',r.producer_variant))} × ${esc(sysRevision(report,'consumer',r.consumer_variant))} passed the same declared case.</p>${sysTag('good','Recorded pass')}</div>`).join('')}</div>`:''}<div class="sys-footnote">${sysI('shield-check',16)} A passing cell is evidence for its declared checks and revisions, not general compatibility or a release authorization.</div></div>`:''}`:sysEmpty('Recorded example unavailable','No bundled report was returned by the local API. The commands below reproduce a synthetic example without a model key.','bug')}
    <div class="sys-sheet sys-setup"><div class="sys-sheet-head"><div><h2>Reproduce it locally</h2><p>Explicitly review and authorize trusted repository code in the terminal. The browser has no execution control.</p></div></div><div class="sys-setup-grid"><div><h3>Synthetic demo</h3><p>Executes a fictional API change and two compatible alternatives. No AI model calls or network access required.</p>${sysCode('python3 demo/crash_lab_demo.py','Terminal')}</div><div><h3>Your own case</h3><p>In a trusted checkout, prepare a manifest with pinned producer and consumer Git revisions. The reported historical archive is not a fresh run.</p>${sysCode('bin/agent-hq crash-lab run release.json --allow-execute \\\n  --report release-result.json --html release-result.html','Terminal')}</div></div><div class="sys-note">${sysI('warning',18)}<p>Temporary snapshots are not an OS sandbox. Local adapters can access host files and the network as the current user. Avoid secrets and personal data in case inputs and reports. This dashboard does not execute arbitrary files.</p></div>${rows.length&&report?.manifest_sha256?`<div class="sys-footnote">Manifest SHA-256 <code>${esc(String(report.manifest_sha256))}</code></div>`:''}</div></section>`;
}

/* ---------- optional local toolchain: bundled evidence only ---------- */
const sysToolchain=()=>sysCatalog().toolchain||{};
function sysBundled(){const evidence=sysToolchain().evidence||{};return evidence.available===true&&evidence.source==='bundled synthetic example'&&evidence.report?.schema===1 ? evidence.report:null;}
const sysRecordedNum=v=>typeof v==='number'&&Number.isFinite(v)&&v>=0?v.toLocaleString('en-US'):'Not recorded';
const sysMeasured=v=>typeof v==='number'&&Number.isFinite(v)&&v>=0;
function sysProofVerdict(value){
  if(value==='pass')return sysTag('good','Pass');
  if(value==='findings')return sysTag('bad','Findings');
  if(value==='fail'||value==='error')return sysTag('bad',value==='fail'?'Fail':'Error');
  if(value==='not_verified'||value==='incomplete'||value==='unsupported'||value==='blocked')return sysTag('warn',({not_verified:'Not verified',incomplete:'Incomplete',unsupported:'Unsupported',blocked:'Blocked'})[value]);
  return sysTag('neutral','Not recorded');
}
function sysToolDetected(value){return value===true?sysTag('good','On server PATH'):value===false?sysTag('warn','Not found on server PATH'):sysTag('neutral','Not verified');}
function sysEvidenceDigest(){const h=sysSha(sysToolchain().evidence?.artifact_sha256);return h.length===64?`<div class="sys-footnote sys-proof-digest">Bundled artifact SHA-256 <code>${esc(h)}</code></div>`:'';}
function sysProofStages(security){return security?.intermediate?[['Before',security.before],['After first repair',security.intermediate],['Final',security.after]]:[['Before',security?.before],['After',security?.after]];}
function sysProofComparisons(stages){
  return `<div class="sys-proof-compare ${stages.length===3?'three-stage':''}">${stages.map(([label,record])=>`<div><div class="sys-proof-state"><span>${esc(label)}</span>${sysProofVerdict(record?.status)}</div><strong class="sys-proof-number">${esc(sysRecordedNum(record?.known_findings))}</strong><span>Observed findings in declared checks</span><small>Source commit <code>${esc(sysSha(record?.source_sha)||'Not recorded')}</code></small></div>`).join('')}</div>`;
}
function sysScannerComparison(stages){
  const names=[...new Set(stages.flatMap(([,record])=>sysArr(record?.scanners).map(s=>s?.name)).filter(n=>typeof n==='string'&&n.length))];
  if(!names.length)return sysEmpty('No scanner results recorded','The bundled report does not include measured scanner results.','shield-check');
  const scannerCell=s=>s?`<div class="sys-proof-cell">${sysProofVerdict(s.status)}<span>${esc(sysMeasured(s.findings)&&(['pass','findings'].includes(s.status)||s.findings>0)?sysRecordedNum(s.findings)+' observed findings':'Finding count not verified')}</span><small>${esc(s.version||'Version not recorded')}</small></div>`:`<div class="sys-proof-cell"><span>Not recorded</span></div>`;
  return `<div class="sys-table-wrap" tabindex="0" role="region" aria-label="Scanner comparison"><table class="sys-proof-table ${stages.length===3?'three-stage':''}"><thead><tr><th scope="col">Scanner</th>${stages.map(([label])=>`<th scope="col">${esc(label)}</th>`).join('')}</tr></thead><tbody>${names.map(name=>`<tr><th scope="row">${esc(name)}</th>${stages.map(([,record])=>`<td>${scannerCell(sysArr(record?.scanners).find(s=>s?.name===name))}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}
function sysScannerInventory(){
  const scanners=sysArr(sysToolchain().scanners);
  return scanners.length?`<div>${scanners.map(scanner=>sysAccessRow('shield-check',scanner.name,'Executable presence only. No live scan is performed by this view.',sysToolDetected(scanner.detected))).join('')}</div>`:sysEmpty('Scanner inventory unavailable','Use the CLI setup instructions to check the local operator environment.','shield-check');
}
function SecurityGate(){
  const security=sysBundled()?.security, stages=sysProofStages(security),has=stages.some(([,record])=>!!record);
  return `<section class="sys-page sys-security-gate">${sysHead('System / Security','Security Gate','Review scanner results from a bundled synthetic before-and-after Git example. The local browser never runs scans.',sysTag(has?'accent':'neutral',has?'Recorded example':'No bundled evidence'))}
    ${has?`<div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Recorded security rehearsal</h2><p>Compared snapshots, not the current workspace. Zero observed findings covers only the declared checks; it is not a security guarantee.</p></div>${sysTag('neutral','Synthetic fixture')}</div>${sysProofComparisons(stages)}${sysEvidenceDigest()}</div>
      <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Scanner results</h2><p>Review every reported state, including incomplete checks. A scanner without verified results is not green.</p></div></div>${sysScannerComparison(stages)}<div class="sys-note">${sysI('warning',18)}<p>OSV-Scanner results may be unverified when a usable vulnerability database is unavailable. Do not infer zero dependency vulnerabilities from an unverified scan. The gate does not certify security or authorize release.</p></div></div>`:sysEmpty('No bundled evidence','No complete before-and-after security report was returned by the local server. Run the gate explicitly against a trusted repository to produce evidence.','shield-check')}
    <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Local scanner availability</h2><p>Detection is independent of the recorded fixture and does not prove a scanner will run or have a current vulnerability database.</p></div>${sysNav('All tool access','Access')}</div>${sysScannerInventory()}</div>
    <div class="sys-sheet sys-setup"><div class="sys-sheet-head"><div><h2>Run in the terminal</h2><p>Review and replace the placeholders with a trusted repository and revision. The command is copied, never executed by this page.</p></div></div>${sysCode('bin/agent-hq security-gate run REPO REF --allow-execute','Local CLI')}<div class="sys-note">${sysI('shield-check',18)}<p>Scanner output may contain sensitive findings. Use authorized repositories and review sanitized output before sharing. Git snapshots are not an OS sandbox.</p></div></div></section>`;
}
function sysVisualMeasure(record,key,unit){const value=record?.[key];return unit?`<span class="sys-proof-measure">${esc(sysMeasured(value)?sysRecordedNum(value)+' '+unit:'Not recorded')}</span>`:sysProofVerdict(value);}
function sysVisualBrowser(browser){
  const B=browser?.before||{},A=browser?.after||{},v=browser?.viewport||{};
  const viewport=sysMeasured(v.width)&&sysMeasured(v.height)?`${v.width} × ${v.height} CSS px`:'Viewport not recorded';
  return `<article class="sys-sheet sys-visual-browser"><div class="sys-sheet-head"><div class="sys-proof-browser-title"><span class="sys-icon-bg">${sysI('check',22)}</span><div><h2>${esc(browser?.name||'Browser')}</h2><p>${esc(browser?.version||'Version not recorded')} · ${esc(viewport)}</p></div></div>${sysProofVerdict(A.status)}</div>
    <table class="sys-proof-table sys-visual-table"><thead><tr><th scope="col">Measured check</th><th scope="col">Before</th><th scope="col">After</th></tr></thead><tbody>
      <tr><th scope="row">Horizontal overflow</th><td>${sysVisualMeasure(B,'overflow_px','px')}</td><td>${sysVisualMeasure(A,'overflow_px','px')}</td></tr><tr><th scope="row">Input height</th><td>${sysVisualMeasure(B,'input_height','px')}</td><td>${sysVisualMeasure(A,'input_height','px')}</td></tr>
      <tr><th scope="row">Tab focus</th><td>${sysVisualMeasure(B,'keyboard')}</td><td>${sysVisualMeasure(A,'keyboard')}</td></tr><tr><th scope="row">axe-core scan</th><td>${sysVisualMeasure(B,'axe')}</td><td>${sysVisualMeasure(A,'axe')}</td></tr><tr><th scope="row">Overall result</th><td>${sysProofVerdict(B.status)}</td><td>${sysProofVerdict(A.status)}</td></tr>
    </tbody></table><div class="sys-proof-pixels"><div><strong>${esc(sysRecordedNum(browser?.changed_pixels))}</strong><span>Pixels changed in comparison</span></div><div><strong>${esc(sysRecordedNum(browser?.repeat_pixels))}</strong><span>Pixels changed on repeat</span></div></div></article>`;
}
function VisualProof(){
  const browsers=sysArr(sysBundled()?.visual?.browsers), has=browsers.length>0;
  return `<section class="sys-page sys-visual-proof">${sysHead('System / Design verification','Visual Proof','Inspect browser measurements from a bundled synthetic before-and-after interface test. This is not a live check of your workspace.',sysTag(has?'accent':'neutral',has?'Recorded example':'No bundled evidence'))}
    ${has?`<div class="sys-sheet sys-visual-intro"><div><div class="sys-kicker">Synthetic fixture / Browser evidence</div><h2>Did the changed interface actually work?</h2><p>The recorded checks measured horizontal overflow, standard input heights, a specific keyboard focus transition, automated accessibility and decoded pixel differences. Inspect exact values rather than trusting a screenshot alone.</p></div><div class="sys-proof-badge">${sysI('check',24)}<strong>${browsers.length}</strong><span>Browser records</span></div></div><div class="sys-visual-grid">${browsers.map(sysVisualBrowser).join('')}</div>${sysEvidenceDigest()}<div class="sys-note">${sysI('warning',18)}<p>The recorded axe scan and Tab step do not certify WCAG accessibility, and a pixel difference cannot measure good design. Browser automation is not physical device testing. No result here authenticates a served Git commit.</p></div>`:sysEmpty('No bundled evidence','No browser measurements were returned by the local server. The CLI can capture a new report from an authorized local test page.','check')}
    <div class="sys-sheet sys-setup"><div class="sys-sheet-head"><div><h2>Capture a fresh report</h2><p>Prepare a trusted loopback manifest and locally available browser dependencies. Run with explicit permission in the terminal; the browser dashboard does not launch test code.</p></div>${sysToolDetected(sysToolchain().node_detected)}</div>${sysCode('bin/agent-hq visual-proof run MANIFEST --output NEW_DIRECTORY --allow-execute','Local CLI')}<div class="sys-note">${sysI('shield-check',18)}<p>Use an isolated fixture without personal data, and review screenshots before sharing. Baselines are read-only; the test does not auto-promote a baseline.</p></div></div></section>`;
}
function sysOptionalInventory(){
  const toolchain=sysToolchain(), pins=sysArr(toolchain.mcp_pins), mcp=sysBundled()?.mcp;
  return `<div class="sys-sheet sys-toolchain-access"><div class="sys-sheet-head"><div><h2>Optional local tools</h2><p>Executable detection and package pins are separate from runtime confirmation, credentials or MCP connections.</p></div>${sysTag('neutral','Read-only inventory')}</div>
    ${sysAccessRow('check','Node.js runtime','Required for optional Visual Proof and browser MCP packages.',sysToolDetected(toolchain.node_detected))}${sysScannerInventory()}
    <div class="sys-split-head"><div><h3>Browser MCP package pins</h3><p class="sys-sub">Pinned dependencies, not installed or connected status.</p></div>${sysTag('neutral',pins.length+' pins')}</div>
    ${pins.length?`<div class="sys-table-wrap"><table class="sys-proof-table sys-mcp-table"><thead><tr><th scope="col">Package</th><th scope="col">Pin / license</th><th scope="col">Recorded synthetic smoke</th></tr></thead><tbody>${pins.map(pin=>{const record=pin.name==='@playwright/mcp'?mcp?.playwright_mcp:pin.name==='chrome-devtools-mcp'?mcp?.chrome_devtools_mcp:null;return `<tr><th scope="row"><code>${esc(pin.name)}</code></th><td>${esc(pin.version||'Not recorded')}<br><small>${esc(pin.license||'License not recorded')}</small></td><td><div class="sys-proof-cell">${sysProofVerdict(record?.browser_interaction)}<span>${esc(sysMeasured(record?.tools_listed)?sysRecordedNum(record.tools_listed)+' listed tools':'Tool count not recorded')}</span><small>${esc(record?.version?'Recorded version '+record.version:'Version not recorded')}</small></div></td></tr>`;}).join('')}</tbody></table></div>`:sysEmpty('No MCP pins available','The optional package inventory was not returned by the local API.','squares-four')}
    <div class="sys-footnote">${sysI('warning',16)} ${mcp?'Smoke evidence comes from a bundled synthetic run, not this installation. '+(mcp.protocol?'Protocol '+esc(mcp.protocol)+'. ':'')+(sysMeasured(mcp.model_calls)?esc(sysRecordedNum(mcp.model_calls))+' recorded model calls.':'Model call count not recorded.'):'No bundled MCP smoke evidence.'} Authentication, current connections and user browser/profile access remain unverified.</div>
    <div class="sys-toolchain-links">${sysNav('Security Gate','Security Gate')}${sysNav('Visual Proof','Visual Proof')}</div></div>`;
}

/* Static UI actions only; never execute copied code, issue network requests or read a path. */
document.addEventListener('click',e=>{
  const copy=e.target.closest('[data-system-copy]');
  if(copy){const content=copy.closest('.sys-code')?.querySelector('pre');if(!content)return;const text=content.textContent;const select=()=>{const sel=getSelection(),range=document.createRange();range.selectNodeContents(content);sel?.removeAllRanges();sel?.addRange(range);toast('Select and copy the text')};if(navigator.clipboard?.writeText)navigator.clipboard.writeText(text).then(()=>toast('Copied')).catch(select);else select();return}
  if(e.target.closest('[data-system-back-skills]')){const active=document.querySelector('.sys-skill-button.on');document.querySelector('#sys-skill-list')?.scrollIntoView({block:'start'});active?.focus({preventScroll:true});return}
  const button=e.target.closest('[data-agent-filter],[data-journal-filter],[data-tool-filter],[data-system-skill],[data-crash-index]');if(!button)return;
  const attr=['data-agent-filter','data-journal-filter','data-tool-filter','data-system-skill','data-crash-index'].find(name=>button.hasAttribute(name));const val=button.getAttribute(attr);
  if(button.hasAttribute('data-agent-filter')){agentFilter=button.dataset.agentFilter;sysAgentProject=''}
  else if(button.hasAttribute('data-journal-filter'))jk=button.dataset.journalFilter;
  else if(button.hasAttribute('data-tool-filter'))sysToolFilter=button.dataset.toolFilter;
  else if(button.hasAttribute('data-system-skill'))sysSkillName=button.dataset.systemSkill;
  else if(button.hasAttribute('data-crash-index'))sysCrashChoice=Number(button.dataset.crashIndex);
  render();
  if(attr==='data-system-skill'&&matchMedia('(max-width:800px)').matches){const detail=document.querySelector('#sys-skill-detail');detail?.scrollIntoView({block:'start'});detail?.querySelector('h2')?.focus({preventScroll:true});}
  else [...document.querySelectorAll('['+attr+']')].find(el=>el.getAttribute(attr)===val)?.focus({preventScroll:true});
});
document.addEventListener('change',e=>{
  if(e.target.id==='sys-agent-project'){sysAgentProject=e.target.value;render()}
  if(e.target.id==='sys-journal-project'){sysJournalProject=e.target.value;render()}
});
