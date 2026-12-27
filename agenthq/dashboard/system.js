/* ---------- local system inventory ---------- */
let agentFilter = 'codex', sysAgentProject = '', jk = '';
let sysSkillName = '', sysCrashChoice = -1, sysToolFilter = 'all';
const sysArr = v => Array.isArray(v) ? v : [];
const sysCatalog = () => S?.capabilities || {};
const sysI = (name, size=20) => typeof icon === 'function' ? icon(name, size) : '';
const sysProject = id => (sysArr(S?.projects).find(p => String(p.id) === String(id)) || {}).name || 'Unassigned';
const sysTag = (tone, label) => `<span class="sys-tag ${tone === 'good' ? 'good' : tone === 'bad' ? 'bad' : tone === 'warn' ? 'warn' : tone === 'accent' ? 'accent' : 'neutral'}">${esc(label)}</span>`;
const sysNav = (label, destination) => `<button class="sys-link" data-view="${esc(destination)}">${esc(label)}${sysI('arrow-right',16)}</button>`;
function sysHead(group, title, description, aside='') {
  return `<div class="sys-head"><div><h1>${esc(title)}</h1>${description?`<p>${esc(description)}</p>`:''}</div>${aside}</div>`;
}
function sysEmpty(title, text, glyph='notebook') {
  return `<div class="sys-empty">${sysI(glyph,28)}<strong>${esc(title)}</strong>${text?`<p>${esc(text)}</p>`:''}</div>`;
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
  return `<label class="sys-filter-label" for="${esc(selectId)}"><span>Project</span><select id="${esc(selectId)}" data-hq-picker data-hq-projects><option value="">All projects</option>${ids.map(id=>`<option value="${esc(id)}" ${current===id?'selected':''}>${esc(sysProject(id))}</option>`).join('')}</select></label>`;
}
const sysDuration = row => {
  if (!row.ended_at) return '—';
  const begin = Date.parse(String(row.started_at||'').replace(' ','T')), end = Date.parse(String(row.ended_at||'').replace(' ','T'));
  if (!Number.isFinite(begin) || !Number.isFinite(end) || end < begin) return '—';
  const m=(end-begin)/60000;
  return m < 1 ? '< 1 min' : m < 60 ? `${Math.round(m)} min` : `${(m/60).toFixed(1)} h`;
};

/* A session is a stored record, not a live process measurement. */
function Agents() { return sessionWorkbench(); }

/* ---------- journal ---------- */
let journalSelection=null;
function journalSelectLocal(id,token){
  journalSelection=id?{id:String(id),token,store:S.project_picker_scope}:null;
}
document.addEventListener('hq-project-selected',()=>{journalSelection=null});
function journalScope(){
  const prefs=typeof pickerPrefs==='function'?pickerPrefs():{},projects=sysArr(S?.projects);
  const global=!!(prefs.activeToken||prefs.lost);
  const p=global?projects.find(x=>prefs.activeToken&&x.scope_token===prefs.activeToken):projects.find(x=>journalSelection&&journalSelection.store===S.project_picker_scope&&String(x.id)===journalSelection.id&&x.scope_token===journalSelection.token);
  return {global,p,lost:!!(prefs.lost||(global||journalSelection)&&!p)};
}
function Journal(){
  const scope=journalScope(),all=sysArr(S.entries),filters=[['','All'],['result','Results'],['decision','Decisions'],['blocker','Blockers'],['note','Notes']];
  // A valid selection with no records is an empty project journal, never
  // permission to fall back to other projects' history.
  const projectEntries=scope.lost?[]:all.filter(e=>!scope.p||String(e.project_id)===String(scope.p.id)),records=projectEntries.filter(e=>!jk||e.kind===jk);
  const kinds={result:['good','Result','check'],decision:['accent','Decision','target'],blocker:['bad','Blocker','warning'],note:['neutral','Note','notebook']};
  return `<section class="sys-page sys-journal">${sysHead('Workspace / Memory','Journal','',sysNav('Browse projects','Projects'))}
    <div class="sys-metrics">${sysMetric('Records',scope.lost?'—':projectEntries.length,'')}${sysMetric('Results',scope.lost?'—':projectEntries.filter(e=>e.kind==='result').length,'','accent')}${sysMetric('Decisions',scope.lost?'—':projectEntries.filter(e=>e.kind==='decision').length,'')}${sysMetric('Blockers',scope.lost?'—':projectEntries.filter(e=>e.kind==='blocker').length,'May be resolved')}</div>
    <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Activity log</h2><p>${records.length} of ${projectEntries.length} recent records</p></div>${scope.global?'<span class="ledger-scope-label">'+esc(scope.p?.name||'Selection expired')+'</span>':(scope.lost?'<label class="sys-filter-label"><span>Project</span><select id="sys-journal-project" data-hq-picker><option disabled selected>Selection expired</option><option value="">All projects</option>'+sysArr(S.projects).map(p=>'<option value="'+mid(p.id)+'">'+esc(p.name)+'</option>').join('')+'</select></label>':sysFilterProject('sys-journal-project',sysArr(S.projects).map(p=>({project_id:p.id})),journalSelection?.id||''))}</div>
      <div class="sys-tabs">${filters.map(([k,n])=>sysTab('journal-filter',k,`${n} · ${projectEntries.filter(e=>!k||e.kind===k).length}`,jk===k)).join('')}</div>
      ${records.length?`<div class="sys-timeline">${records.map(e=>{const [tone,name,glyph]=kinds[e.kind]||['neutral','Entry','notebook'];const text=String(e.text||'');return `<article class="sys-entry"><div class="sys-timeline-icon">${sysI(glyph,20)}</div><div class="sys-entry-content"><div class="sys-entry-meta">${sysTag(tone,name)}<span>${esc(sysProject(e.project_id))}</span><span>${esc(e.actor||'Unknown actor')}</span><time>${esc(ago(e.ts)||'Unknown time')}</time></div>${text.length>320?`<details class="sys-log-detail"><summary>${esc(text.slice(0,320))}… <span>Read full entry</span></summary><p>${esc(text)}</p></details>`:`<p>${esc(text)}</p>`}</div></article>`}).join('')}</div>`:sysEmpty(scope.lost?'Project selection expired':scope.p&&!projectEntries.length?'No recent journal entries for this project':'No entries match',scope.lost?'Choose a current project.':projectEntries.length?'Try another filter.':scope.p?'Notes and results recorded here will appear in the journal.':'Journal entries appear here as work is recorded.')}
    </div></section>`;
}

/* ---------- capabilities: three strata, then the actual interface catalog ---------- */
const sysHookNotes = {SessionStart:'Registers or resumes the project and supplies a briefing.',UserPromptSubmit:'Supplies project, session and turn context.',PostToolUse:'Records deduplicated event metadata, not content.',Stop:'Reminds after observed activity without a matching result.',SessionEnd:'Closes the session and clears turn-event metadata.'};
function sysCapability(iconName,title,desc,destination,label){return `<div class="sys-map-item"><span class="sys-icon-bg">${sysI(iconName,22)}</span><div><h3>${esc(title)}</h3><p>${esc(desc)}</p></div>${destination?sysNav(label||'Inspect',destination):''}</div>`;}
function Capabilities(){
  const cap=sysCatalog(), tools=sysArr(cap.tools), skills=sysArr(cap.skills), hooks=sysArr(cap.hooks);
  return `<section class="sys-page sys-capabilities">${sysHead('System / Architecture','Capabilities','Bundled interfaces and local tools. Activation is checked separately.',cap.version?sysTag('accent',`Version ${cap.version}`):sysTag('neutral','Version unavailable'))}
    <div class="sys-architecture"><div class="sys-arch-main"><div class="sys-arch-title"><div class="sys-kicker">Execution architecture</div><h2>The local control plane</h2></div>
      <div class="sys-layer"><div class="sys-layer-label"><b>01</b><span>Coordinate</span></div><div class="sys-layer-items">${sysCapability('folder','Projects & tasks','Briefing, atomic claims, due dates, review.','Projects','Projects')}${sysCapability('notebook','Persistent memory','Persistent SQLite journal.','Journal','Journal')}</div></div>
      <div class="sys-layer"><div class="sys-layer-label"><b>02</b><span>Execute</span></div><div class="sys-layer-items">${sysCapability('target','Mission runtime','Pinned Git bases, isolated worktrees, checkpoints.','Missions','Missions')}${sysCapability('robot','Session records','Hook history · not live processes.','Agents','Agents')}</div></div>
      <div class="sys-layer"><div class="sys-layer-label"><b>03</b><span>Verify</span></div><div class="sys-layer-items">${sysCapability('shield-check','Exact-commit checks','Authorized Python, Node and Git checks.','Missions','Evidence')}${sysCapability('bug','Crash Lab','Cross-version API checks.','Crash Lab','Crash Lab')}${sysCapability('shield-check','Security Gate','Scanner evidence at exact revisions.','Security Gate','Security Gate')}${sysCapability('check','Visual Proof','Browser, accessibility and pixel checks.','Visual Proof','Visual Proof')}</div></div>
    </div><aside class="sys-arch-side"><div class="sys-kicker">Runtime boundary</div><h2>Integration surfaces</h2><div class="sys-interface"><span>CLI</span><strong>Local operator</strong><small>Explicit execution opt-in.</small></div><div class="sys-interface"><span>MCP</span><strong>${esc(tools.length)} tool definitions</strong><small>Metadata tools, not remote execution.</small></div><div class="sys-interface"><span>Hooks</span><strong>${esc(hooks.length)} event definitions</strong><small>Bundled · invocation unverified.</small></div><div class="sys-interface"><span>Skills</span><strong>${esc(skills.length)} bundled</strong><small>Guidance, not permissions.</small></div><div class="sys-arch-links">${sysNav('MCP connections','MCP')}${sysNav('Browse skills','Skills')}${sysNav('Local access','Access')}</div></aside></div>
    ${sysMcpDefinitions()}
    <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Lifecycle hooks</h2><p>Bundled · activation unverified.</p></div>${sysTag('neutral',`${hooks.length} definitions`)}</div>${hooks.length?`<div class="sys-hook-list">${hooks.map(name=>`<div><span class="sys-icon-bg">${sysI('clock',18)}</span><code>${esc(name)}</code><p>${esc(sysHookNotes[name]||'Bundled lifecycle event.')}</p>${sysTag('neutral','Bundled')}</div>`).join('')}</div>`:sysEmpty('No hook definitions available','Check the packaged installation or run doctor.','clock')}</div></section>`;
}

function sysMcpDefinitions(){
  const tools=sysArr(sysCatalog().tools);
  const kinds=[['all','All',tools],['mission','Mission tools',tools.filter(t=>String(t.name).startsWith('mission_'))],['project','Project tools',tools.filter(t=>!String(t.name).startsWith('mission_'))]];
  const chosen=kinds.find(([k])=>k===sysToolFilter)||kinds[0];
  return `<div class="sys-sheet sys-registry"><div class="sys-sheet-head"><div><h2>MCP tool registry</h2><p>Bundled · connection unverified.</p></div>${sysTag('neutral',`${tools.length} definitions`)}</div>
      <div class="sys-tabs">${kinds.map(([key,label,items])=>sysTab('tool-filter',key,`${label} · ${items.length}`,chosen[0]===key)).join('')}</div>
      ${chosen[2].length?`<div class="sys-tool-list">${chosen[2].map(t=>`<details class="sys-tool"><summary><span class="sys-tool-mark">${sysI(String(t.name).startsWith('mission_')?'target':'list-checks',18)}</span><div><code>${esc(t.name)}</code><small>${esc(String(t.name).startsWith('mission_')?'Mission workflow':'Project workflow')}</small></div>${sysI('caret-down',16)}</summary><div class="sys-tool-detail"><p>${esc(t.description||'No description exported.')}</p><small>MCP server only; no browser execution.</small></div></details>`).join('')}</div>`:sysEmpty('No tool definitions available','The local catalog could not provide this interface list.','squares-four')}</div>`;
}
function MCP(){
  const tools=sysArr(sysCatalog().tools), pins=sysArr(sysToolchain().mcp_pins);
  return `<section class="sys-page sys-mcp">${sysHead('Tools','MCP','',sysNav('Access settings','Access'))}
    <hq-project-registry kind="mcp"></hq-project-registry>
    <div class="sys-mcp-overview">
      <div class="sys-mcp-summary"><span class="sys-icon-bg">${sysI('list-checks',20)}</span><div><h3>Agent HQ tool definitions</h3><p>Bundled, not live.</p></div><strong>${tools.length}</strong></div>
      <div class="sys-mcp-summary"><span class="sys-icon-bg">${sysI('squares-four',20)}</span><div><h3>Optional package pins</h3><p>Pinned, not installed.</p></div><strong>${pins.length}</strong></div>
    </div>
    ${sysMcpDefinitions()}
    ${sysOptionalInventory()}
    <details class="sys-sheet sys-setup-inline"><summary>Inspect local connections (CLI)</summary><div><p>Metadata-only listings; no credentials or external discovery.</p>${sysCode('bin/agent-hq -p PROJECT registry list','Terminal')}</div></details></section>`;
}

/* ---------- skills ---------- */
const sysSkillUses={
  'agent-hq':'Coordinate work before starting: load the briefing, record tasks, and log handoff results.',
  'architecture-boundary':'Review module ownership and dependencies before changing code across layers.',
  'backend-contract':'Check request, response and error contracts with reproducible tests.',
  'docs-replay':'Replay documented workflows and capture places where the instructions drift.',
  'frontend-state':'Inspect state transitions, empty and error states, and UI interaction behavior.',
  'performance-budget':'Measure a concrete performance budget and compare the same baseline after changes.',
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
const sysSkillTitle=name=>({'agent-hq':'Agent HQ','ui-design':'UI design','crash-lab':'Crash Lab','backend-contract':'Backend contract','frontend-state':'Frontend state','docs-replay':'Docs replay','spec-first':'Spec first'}[name]||name.replace(/-/g,' ').replace(/^./,c=>c.toUpperCase()));
function sysSkillDetail(selection){
  if(!selection)return '';
  return `<button type="button" class="sys-skill-return sys-link" data-system-back-skills>All skills</button><div class="sys-skill-intro"><span class="sys-icon-bg large">${sysI('list-checks',22)}</span></div><h2 tabindex="-1">${esc(sysSkillTitle(selection.name))}</h2><p class="sys-read-desc">${esc(sysSkillUses[selection.name]||selection.description||'Bundled workflow')}</p>${selection.content?`<details class="sys-skill-content"><summary>Full workflow instructions</summary>${sysSkillContent(selection.content)}</details>`:`<div class="sys-footnote">Full instructions are in the bundled skill file.</div>`}`;
}
function sysSelectSkill(button){
  const selected=sysArr(sysCatalog().skills).find(s=>s.name===button.dataset.systemSkill);
  const detail=document.querySelector('#sys-skill-detail');
  if(!selected||!detail)return;
  if(sysSkillName!==selected.name){
    sysSkillName=selected.name;
    for(const row of document.querySelectorAll('[data-system-skill]')){
      const active=row.dataset.systemSkill===sysSkillName;
      row.classList.toggle('on',active);
      row.setAttribute('aria-pressed',String(active));
    }
    // Preserve the list, project selector, loaded pin state and pending
    // configuration review. Repeated selection preserves expanded content.
    detail.innerHTML=sysSkillDetail(selected);
  }
  if(matchMedia('(max-width:800px)').matches){
    detail.scrollIntoView({block:'start'});
    detail.querySelector('h2')?.focus({preventScroll:true});
  }else button.focus({preventScroll:true});
}
function Skills(){
  const skills=sysArr(sysCatalog().skills);if(!skills.some(s=>s.name===sysSkillName))sysSkillName=skills[0]?.name||'';const selection=skills.find(s=>s.name===sysSkillName);
  return `<section class="sys-page sys-skills">${sysHead('Tools','Skills','',`<button type="button" class="btn" data-system-pins>Manage project pins ${sysI('arrow-right',16)}</button>`)}
    ${skills.length?`<div class="sys-skill-layout"><aside class="sys-sheet sys-skill-list" id="sys-skill-list"><div class="sys-sheet-head"><div><h2>Skill library</h2><p data-skill-summary>Choose a project to see its pins</p></div>${sysTag('neutral',skills.length+' bundled')}</div><div class="sys-skill-buttons">${skills.map(item=>`<button class="sys-skill-button ${item.name===sysSkillName?'on':''}" data-system-skill="${esc(item.name)}" aria-pressed="${item.name===sysSkillName?'true':'false'}"><span class="sys-skill-icon">${sysI('books',18)}</span><span class="sys-skill-overview"><strong>${esc(sysSkillTitle(item.name))}</strong></span><span data-skill-state class="sys-skill-state">Bundled</span></button>`).join('')}</div></aside>
    <article class="sys-sheet sys-skill-detail" id="sys-skill-detail">${sysSkillDetail(selection)}</article></div>`:sysEmpty('Skill catalog not available','The local API did not return bundled skill definitions. Verify the installation with doctor.','books')}
    <hq-project-registry kind="skill" id="sys-project-pins"></hq-project-registry>
    <details class="sys-sheet sys-setup-inline"><summary>Export project workflows (CLI)</summary><div><p>Export the selected project’s enabled guidance. No agent runs automatically.</p>${sysNav('Installation and access','Access')}${sysCode('bin/agent-hq -p PROJECT registry context','Export enabled skills')}</div></details></section>`;
}

/* ---------- access and configuration ---------- */
function sysAccessStatus(value, evidence=false){if(value===true)return sysTag(evidence?'accent':'good',evidence?'Configured evidence':'Detected locally');if(value===false)return sysTag('warn',evidence?'No receipt detected':'Not detected');return sysTag('neutral','Not verified');}
function sysAccessRow(iconName,title,desc,badge){return `<div class="sys-access-row"><span class="sys-icon-bg">${sysI(iconName,20)}</span><div><h3>${esc(title)}</h3>${desc?`<p>${esc(desc)}</p>`:''}</div>${badge}</div>`;}
const modeNames={solo:'Solo',private:'Private remote'};
const modeDescriptions={solo:'Local workspace for one owner',private:'Private TLS metadata access'};
const modeIcons={solo:'house',private:'shield-check'};
const modeProviders={codex:'Codex',opencode:'OpenCode','claude-code':'Claude Code',copilot:'GitHub Copilot CLI',acp:'Agent Client Protocol'};
const modeCheckNames={supported_host:'Host support',python:'Python',git:'Git',docker_cli:'Docker CLI',xcode_cli:'Xcode CLI',database:'Database integrity',private_storage:'Owner-only storage',schema:'DB schema',restore_state:'Restore state',backup:'Backup',network_boundary:'Network boundary'};
const modeCheckValues={
 'pass':'Passed','blocked':'Blocked','present':'Detected','missing':'Not detected','present-not-runtime-verified':'Detected · runtime not verified',
 'present-not-sdk-verified':'Detected · SDK not verified','not-observed':'Not observed','unavailable':'Unavailable','unknown':'Unknown',
 'current':'Current','migration-required':'Migration required','needs-owner-only-permissions':'Owner-only permissions needed',
 'review-required':'Review required','not-marked-restored':'No restore marker','not-checked':'Not checked',
 'integrity-pass-location-not-verified':'Integrity passed · location unknown','invalid-or-unavailable':'Invalid or unavailable',
 'trusted-loopback-only':'Loopback only','private-tls-auth-unverified':'Private TLS/auth unverified',
 'team-ingress-and-auth-unverified':'Team ingress/auth unverified'
};
const modeRuntimeNames={'local-service-smoke':'Local service smoke test','authorized-agent-execution':'Authorized agent execution','external-backup-restore':'Off-host backup and restore','private-tls-client-authentication':'Private TLS client authentication','team-authenticated-ingress-and-role-revocation':'Team ingress and role revocation'};
function sysProviderInventory(rows){
  return '<section class="sys-sheet mode-provider-sheet"><div class="sys-sheet-head"><div><h2>Provider runtimes</h2><p>Presence, launch support and account authorization are independent.</p></div></div>'+
    (rows.length?'<div class="mode-provider-list">'+rows.map(r=>{
      const native=r.execution==='native',present=r.present===true;
      return '<article class="mode-provider"><div><strong>'+esc(modeProviders[r.provider]||r.provider)+'</strong><div class="mode-provider-status">'+sysTag(present?'good':r.present===false?'warn':'neutral',present?'On server PATH':r.present===false?'CLI not found':'CLI not applicable')+sysTag('neutral',native?'Native adapter':'Launch not validated')+'</div></div><dl><dt>Authorization</dt><dd>'+esc(r.authorization==='unverified'?'Not verified':'Unknown')+'</dd><dt>Model access</dt><dd>'+esc(r.model_access==='unverified'?'Not verified':'Unknown')+'</dd></dl></article>'
    }).join('')+'</div>':'<p class="mode-empty">Provider inventory unavailable.</p>')+
    '<details class="sys-note"><summary>Verify a provider locally</summary><p><code>bin/agent-hq providers probe PROVIDER</code> · version/help only. Account sign-in and an authorized run are separate checks.</p></details></section>';
}
class ModeReadiness extends HTMLElement{
 connectedCallback(){
  this.seq=0;this.mode='solo';this.scope=typeof S?.project_picker_scope==='string'&&/^[a-f0-9]{24}$/.test(S.project_picker_scope)?'agent-hq.mode-choice:'+S.project_picker_scope:null;
  try{const held=this.scope&&localStorage.getItem(this.scope);if(Object.prototype.hasOwnProperty.call(modeNames,held))this.mode=held}catch(_){}
  this.render();this.read();
 }
 disconnectedCallback(){this.seq++}
 render(){
  this.innerHTML='<section class="sys-sheet mode-readiness"><div class="sys-sheet-head"><div><h2>Deployment target</h2><p>Preference in this browser only. Access and network binding stay unchanged.</p></div><button class="btn" type="button" data-mode-refresh>Refresh readiness</button></div>'+
   '<div class="mode-choices" role="group" aria-label="Deployment target">'+Object.keys(modeNames).map(mode=>'<button class="mode-choice" type="button" data-target-mode="'+mode+'" aria-pressed="'+(mode===this.mode)+'">'+sysI(modeIcons[mode],22)+'<span><strong>'+modeNames[mode]+'</strong><small>'+modeDescriptions[mode]+'</small></span></button>').join('')+'</div><div class="mode-results" data-mode-result aria-live="polite"></div></section><div data-mode-providers></div>';
  this.querySelector('[data-mode-refresh]').onclick=()=>this.read();
  for(const button of this.querySelectorAll('[data-target-mode]'))button.onclick=()=>{
   this.mode=button.dataset.targetMode;for(const other of this.querySelectorAll('[data-target-mode]'))other.setAttribute('aria-pressed',String(other===button));
   try{if(this.scope)localStorage.setItem(this.scope,this.mode)}catch(_){}
   this.read()
  };
 }
 async read(){
  const seq=++this.seq,mode=this.mode,slot=this.querySelector('[data-mode-result]'),providers=this.querySelector('[data-mode-providers]');
  const current=()=>this.isConnected&&seq===this.seq&&this.mode===mode;
  slot.textContent='Checking selected target…';slot.dataset.resultState='loading';providers.replaceChildren();
  try{
   const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'selfhost_mode_readiness',mode})}),result=await response.json();
   if(!current())return;
   if(!response.ok||result.schema!=='agenthq.selfhost-readiness/1'||result.mode!==mode||result.scope!=='local-read-only'||result.mode_runtime_ready!==false||result.public_listener_authorized!==false||result.network_boundary_verified!==false||result.automatic_install!==false)throw Error('Invalid diagnostic');
   const blockers=sysArr(result.blocking_prerequisites),checks=result.checks||{},remaining=sysArr(result.remaining_runtime_checks);
   const ready=result.mode_prerequisites_ready===true&&mode==='solo'&&!blockers.length;
   const values=value=>modeCheckValues[value]||'Unknown';
   slot.dataset.resultState=ready?'prerequisites-pass':'blocked';
   slot.innerHTML='<div class="mode-summary"><div><h3>'+esc(modeNames[mode])+' readiness</h3><p>Local host: '+esc(result.host||'Unknown')+'</p></div>'+sysTag(ready?'good':'warn',ready?'Local prerequisites passed':'Prerequisites blocked')+sysTag('neutral','Runtime not verified')+'</div>'+
    '<div class="mode-evidence"><div><h3>Prerequisites</h3><dl>'+Object.entries(checks).filter(([key])=>Object.prototype.hasOwnProperty.call(modeCheckNames,key)).map(([key,value])=>'<dt>'+esc(modeCheckNames[key])+'</dt><dd>'+esc(values(value))+'</dd>').join('')+'</dl></div>'+
    '<div><h3>Next steps</h3>'+(blockers.length?'<ul class="mode-blockers">'+blockers.map(x=>'<li><strong>'+esc(modeCheckNames[x.check]||'Prerequisite')+'</strong><span>'+esc(values(x.observed))+'</span></li>').join('')+'</ul>':'<p class="mode-empty">No blocking local prerequisite observed.</p>')+
    '<ul class="mode-pending">'+remaining.map(x=>'<li>'+esc(modeRuntimeNames[x]||'Independent runtime check')+'<span>Not verified</span></li>').join('')+'</ul></div></div>'+
    '<details class="mode-setup"><summary>Owner setup guide</summary><p>Use <code>docs/self-hosting.md</code>'+(mode==='private'?' and <code>docs/private-access.md</code> to provision and authenticate private access.':mode==='team'?' and <code>docs/team-access.md</code> for deployment, role checks and separate authenticated ingress.':' for local installation and backup validation.')+'</p><code>bin/agent-hq selfhost readiness --db /absolute/workspace.sqlite --mode '+esc(mode)+'</code><p>Never expose the legacy local dashboard. The diagnostic does not install, sign in or start services.</p></details>';
   providers.innerHTML=sysProviderInventory(sysArr(result.agent_availability));
  }catch(_){if(current()){slot.dataset.resultState='unavailable';slot.textContent='Readiness unavailable. Refresh to retry. Access remains unchanged.'}}
 }
}
customElements.define('hq-mode-readiness',ModeReadiness);
function Access(){
  const checks=sysCatalog().checks||{};
  return `<section class="sys-page sys-access">${sysHead('System / Trust boundary','Access','',sysNav('MCP connections','MCP'))}
    <hq-mode-readiness></hq-mode-readiness>
    <div class="sys-access-layout"><div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Installation and trust</h2></div></div>${sysAccessRow('shield-check','Managed installation receipt','Receipt evidence; plugin/manual may omit it.',sysAccessStatus(checks.managed_receipt,true))}${sysAccessRow('squares-four','MCP connections','Manage and inspect connections in MCP.',sysNav('Open MCP','MCP'))}</div>
      <aside class="sys-sheet sys-access-side"><div class="sys-kicker">Access policy</div><h2>Local by design</h2>${sysAccessRow('shield-check','Google / GitHub connectors','No remote account management.',sysTag('neutral','Not supported'))}${sysAccessRow('warning','Host execution','CLI opt-in; Git is not an OS sandbox.',sysTag('neutral','Explicit opt-in'))}<div class="sys-note">${sysI('warning',18)}<p>Keep dashboard local. No secrets in journal or reports.</p></div></aside></div>
    ${sysOptionalInventory({includeMcp:false})}
    <details class="sys-sheet sys-setup"><summary>Installation guide</summary><p>Local setup. Provider authorization is separate.</p><div class="sys-setup-grid"><div><div class="sys-step-no">01</div><h3>Managed Codex integration</h3><p>Install the HQ integration for a supported local agent.</p>${sysCode('bin/agent-hq install\nbin/agent-hq doctor','Terminal')}</div><div><div class="sys-step-no">02</div><h3>Verify Codex hooks</h3><p>Restart Codex and review hooks. Doctor checks MCP, not model access.</p>${sysCode('/hooks','Inside Codex')}</div><div><div class="sys-step-no">Alternative</div><h3>Plugin installation</h3><p>Choose one installation method. Requires local marketplaces.</p>${sysCode('codex plugin marketplace add "$PWD"\ncodex plugin add agent-hq@agent-hq-local','Terminal')}</div></div></details></section>`;
}

/* ---------- Crash Lab: checked-in evidence, never a live execution surface ---------- */
const sysExampleDigest='398a6c16dd3ba6bdd1284e5470fc677db013bb00a2ab1453d29784fac39828f9';
const sysCaseValue=v=>{try { return JSON.stringify(v??null,null,2); } catch(_){return 'Unavailable';}};
const sysVerdict=status=>status==='pass'?sysTag('good','Pass'):status==='mismatch'?sysTag('bad','Mismatch'):status==='error'?sysTag('warn','Error'):sysTag('neutral','Not recorded');
function sysSha(sha){return typeof sha==='string'&&/^[a-f0-9]{40,64}$/.test(sha)?sha:'';}
function sysRevision(report, side, variant){const known=report.manifest_sha256===sysExampleDigest;if(!known)return String(variant||'Unknown');let tags=side==='producer'?{base:'2.0.1',head:'2.1.0'}:{base:'2.11.3',head:'3.1.6'};return tags[variant]||String(variant||'Unknown');}
function sysSameCase(a,b){return !!a&&!!b&&a.id===b.id&&sysCaseValue(a.input)===sysCaseValue(b.input)&&sysCaseValue(a.expected)===sysCaseValue(b.expected);}
function sysCrashExample(){
 const lab=sysCatalog().crash_lab||{}, report=lab.available?lab.report:null, checks=sysArr(report?.producer_checks), rows=sysArr(report?.rows);
 const count=s=>rows.filter(r=>r.status===s).length, historical=report?.manifest_sha256===sysExampleDigest;
 const uniqueRows=[...new Map(rows.map(r=>[`${r.consumer}\u0000${r.consumer_variant}`,r])).values()];
 const variants=[...new Set(checks.map(c=>c.variant).concat(rows.map(r=>r.producer_variant)))];
 let choice=sysCrashChoice>=0&&sysCrashChoice<rows.length?sysCrashChoice:rows.findIndex(r=>r.status==='mismatch');if(choice<0&&rows.length)choice=0;
 const chosen=rows[choice], cases=sysArr(chosen?.cases), failing=chosen?.counterexample||cases.find(c=>c.status==='mismatch')||cases[0];
 const remedies=chosen?.status==='mismatch'&&failing?rows.filter(r=>r.consumer===chosen.consumer&&r.status==='pass'&&((r.producer_variant===chosen.producer_variant)!==(r.consumer_variant===chosen.consumer_variant))&&sysArr(r.cases).some(c=>c.status==='pass'&&sysSameCase(c,failing))):[];
 return `<div class="sys-archived-example">
    ${rows.length?`<div class="sys-crash-hero"><div class="sys-kicker">${historical?'Historical case / Pallets issue #1596':'Checked-in case'}</div><h2>${esc(report.title||'Compatibility evidence')}</h2><p>${historical?'MarkupSafe 2.1.0 removes a symbol used by older Jinja. The producer’s own escape smoke check passes; the mixed-version consumer fails.':'Compare the independently recorded inputs and outputs on exact producer and consumer revisions.'}</p>${historical?'<a class="sys-external" href="https://github.com/pallets/jinja/issues/1596" target="_blank" rel="noopener noreferrer">Published upstream issue '+sysI('arrow-right',16)+'</a>':''}</div>
      <div class="sys-metrics">${sysMetric('Comparisons',rows.length,'')}${sysMetric('Passed',count('pass'),'','good')}${sysMetric('Mismatches',count('mismatch'),'','bad')}${sysMetric('Errors',count('error'),'','warn')}</div>
      <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Compatibility matrix</h2><p>Recorded contract only; select a cell.</p></div>${sysTag('neutral','Not live')}</div><div class="sys-matrix-wrap"><table class="sys-matrix ${variants.length>2?'wide':''}"><thead><tr><th>Consumer ↓<br><span>Producer →</span></th>${variants.map(v=>{const c=checks.find(x=>x.variant===v);return `<th><strong>${esc(historical?'MarkupSafe ':'')}${esc(sysRevision(report,'producer',v))}</strong><small>${esc(v)}</small>${c?`<div class="sys-smoke">Smoke ${sysVerdict(c.status)}</div>`:'<small>No smoke result</small>'}</th>`;}).join('')}</tr></thead><tbody>${uniqueRows.map(r=>`<tr><th><strong>${esc(historical?'Jinja':r.consumer)} ${esc(sysRevision(report,'consumer',r.consumer_variant))}</strong><small>${esc(r.consumer_variant)}</small><code>${esc(sysSha(r.consumer_sha).slice(0,12))}</code></th>${variants.map(v=>{const idx=rows.findIndex(a=>a.consumer===r.consumer&&a.consumer_variant===r.consumer_variant&&a.producer_variant===v);const x=rows[idx];return `<td>${x?`<button type="button" data-crash-index="${idx}" aria-pressed="${idx===choice?'true':'false'}" class="sys-matrix-cell ${x.status==='pass'?'pass':x.status==='mismatch'?'mismatch':x.status==='error'?'error':''} ${idx===choice?'selected':''}">${sysVerdict(x.status)}<span>${sysArr(x.cases).filter(c=>c.status==='pass').length}/${sysArr(x.cases).length} cases passed</span>${sysI('arrow-right',16)}</button>`:'<span class="sys-sub">Not recorded</span>'}</td>`}).join('')}</tr>`).join('')}</tbody></table></div></div>
      ${chosen?`<div class="sys-sheet sys-run-detail"><div class="sys-sheet-head"><div><div class="sys-kicker">Selected comparison</div><h2>${esc(sysRevision(report,'producer',chosen.producer_variant))} × ${esc(sysRevision(report,'consumer',chosen.consumer_variant))}</h2><p>${esc(failing?.id||'No case')} · ${esc(chosen.consumer)}</p></div>${sysVerdict(chosen.status)}</div><div class="sys-sha-grid"><div><span>Producer commit</span><code>${esc(sysSha(chosen.producer_sha)||'Unavailable')}</code></div><div><span>Consumer commit</span><code>${esc(sysSha(chosen.consumer_sha)||'Unavailable')}</code></div></div>${failing?`<div class="sys-output-grid"><div>${sysCode(sysCaseValue(failing.input),'Input')}</div><div>${sysCode(sysCaseValue(failing.expected),'Expected output')}</div><div>${sysCode(sysCaseValue(failing.actual),'Recorded actual output')}</div></div>`:''}${remedies.length?`<div class="sys-remedies"><h3>Measured alternate revisions</h3>${remedies.map(r=>`<div><span class="sys-icon-bg">${sysI('check',20)}</span><p><strong>${r.producer_variant===chosen.producer_variant?'Consumer change':'Producer change'}</strong><br>${esc(sysRevision(report,'producer',r.producer_variant))} × ${esc(sysRevision(report,'consumer',r.consumer_variant))} passed the same declared case.</p>${sysTag('good','Recorded pass')}</div>`).join('')}</div>`:''}<div class="sys-footnote">${sysI('shield-check',16)} Declared checks only · not release authorization.</div></div>`:''}`:sysEmpty('Recorded example unavailable','Use the synthetic demo in the CLI.','bug')}
    <details class="sys-sheet sys-setup"><summary>Reproduce locally (CLI)</summary><p>Review and authorize trusted code in the terminal.</p><div class="sys-setup-grid"><div><h3>Synthetic demo</h3><p>Synthetic API change · no model or network calls.</p>${sysCode('python3 demo/crash_lab_demo.py','Terminal')}</div><div><h3>Your own case</h3><p>Trusted checkout; pin producer and consumer revisions.</p>${sysCode('bin/agent-hq crash-lab run release.json --allow-execute \\\n  --report release-result.json --html release-result.html','Terminal')}</div></div><div class="sys-note">${sysI('warning',18)}<p>Not an OS sandbox. Adapters can access host files/network. No secrets or personal data in reports.</p></div>${rows.length&&report?.manifest_sha256?`<div class="sys-footnote">Manifest SHA-256 <code>${esc(String(report.manifest_sha256))}</code></div>`:''}</details></div>`;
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
  return scanners.length?`<div>${scanners.map(scanner=>sysAccessRow('shield-check',scanner.name,'PATH detection only.',sysToolDetected(scanner.detected))).join('')}</div>`:sysEmpty('Scanner inventory unavailable','Use the CLI setup instructions to check the local operator environment.','shield-check');
}
function sysSecurityExample(){
  const security=sysBundled()?.security, stages=sysProofStages(security),has=stages.some(([,record])=>!!record);
  return `<div class="sys-archived-example">
    ${has?`<div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Recorded security rehearsal</h2><p>Synthetic snapshots · findings in declared checks only.</p></div>${sysTag('neutral','Synthetic fixture')}</div>${sysProofComparisons(stages)}${sysEvidenceDigest()}</div>
      <div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Scanner results</h2></div></div>${sysScannerComparison(stages)}<div class="sys-note">${sysI('warning',18)}<p>Missing OSV database ≠ zero findings. No security certification or release authorization.</p></div></div>`:sysEmpty('No bundled evidence','Run the gate on a trusted repository.','shield-check')}

    <details class="sys-sheet sys-setup"><summary>Run in terminal</summary><p>Use a trusted repo and revision. Copy and run locally.</p>${sysCode('bin/agent-hq security-gate run REPO REF --allow-execute','Local CLI')}<div class="sys-note">${sysI('shield-check',18)}<p>Review sensitive scanner output before sharing. Git snapshots are not a sandbox.</p></div></details></div>`;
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
function sysVisualExample(){
  const browsers=sysArr(sysBundled()?.visual?.browsers), has=browsers.length>0;
  return `<div class="sys-archived-example">
    ${has?`<div class="sys-sheet sys-visual-intro"><div><h2>Synthetic browser evidence</h2></div><div class="sys-proof-badge">${sysI('check',24)}<strong>${browsers.length}</strong><span>Browser records</span></div></div><div class="sys-visual-grid">${browsers.map(sysVisualBrowser).join('')}</div>${sysEvidenceDigest()}<div class="sys-note">${sysI('warning',18)}<p>Not WCAG certification, design quality, physical-device testing or served-commit authentication.</p></div>`:sysEmpty('No bundled evidence','Capture a report via CLI.','check')}
    <details class="sys-sheet sys-setup"><summary>Capture fresh report (CLI)</summary><p>Trusted loopback manifest and local browser dependencies required.</p>${sysToolDetected(sysToolchain().node_detected)}${sysCode('bin/agent-hq visual-proof run MANIFEST --output NEW_DIRECTORY --allow-execute','Local CLI')}<div class="sys-note">${sysI('shield-check',18)}<p>Use isolated fixtures; review screenshots. Baselines are read-only.</p></div></details></div>`;
}
/* Verification views: inspect the selected registration first. Historical
   examples are available only through an explicit secondary disclosure. */
const sysVerificationKinds={
 crash:{title:'Crash Lab',cls:'sys-crash-lab',kind:'crash',description:'Compare API behavior across producer and consumer revisions.',guide:'Use a reviewed qa crash manifest with pinned producer and consumer commits.',example:sysCrashExample},
 security:{title:'Security Gate',cls:'sys-security-gate',kind:'security',description:'Run local checks on a pinned source revision.',guide:'Use a reviewed qa security manifest and an optional authorized offline advisory database.',example:sysSecurityExample},
 visual:{title:'Visual Proof',cls:'sys-visual-proof',kind:'browser',description:'Check browser geometry, accessibility signals and visual changes.',guide:'Use a reviewed qa browser manifest for committed static files and local browsers.',example:sysVisualExample}
};
const sysQaSource={local:'Local compatibility matrix',synthetic:'Synthetic compatibility matrix',local_native_scanners:'Local native scanners',committed_static_browser_bundle:'Committed static browser bundle',committed_static_journey_bundle:'Committed static user journey'};
const sysQaArchiveReason={checkpoint_changed:'Checkpoint changed',superseded:'Superseded attempt',other_revision:'Different committed revision'};
const sysJourneyGate={bound_pass:'Required gate · passed',bound_fail:'Required gate · failed',bound_incomplete:'Required gate · incomplete',unbound_required:'Receipt not bound to required gate',historical:'Historical receipt',supplemental:'Supplemental receipt'};
function sysJourneyCase(c){
 const steps=sysArr(c.steps),index=steps.findIndex(s=>s.status==='fail');
 const summary=index>=0?'Stopped at step '+(index+1)+' of '+steps.length+' · '+steps[index].id:
  c.status==='pass'?'Completed all '+steps.length+' steps':'The browser could not finish this check.';
 const detail=steps.map((step,i)=>'<div class="sys-journey-step"><span>'+esc((i+1)+'. '+step.id)+' · '+esc(step.action)
  +(step.assertion?' / '+esc(step.assertion):'')+(step.failure_class?' · '+esc(step.failure_class.replaceAll('_',' ')):'')
  +'</span>'+sysProofVerdict(step.status)+'</div>').join('');
 return '<div class="sys-journey-case"><div><span>'+esc(c.browser)+' '+esc(c.width)+' × '+esc(c.height)+' · '+esc(c.theme)+'</span>'
  +sysProofVerdict(c.status)+'</div><p class="sys-journey-summary">'+esc(summary)+'</p>'+detail+'</div>';
}
function sysQaRecord(row,archived=false){
 const info=row.kind==='journey'?'<p>'+esc(row.scenario_id)+' · '+esc(sysJourneyGate[row.gate]||'Recorded receipt')+'</p><div class="sys-qa-browser-grid">'+['baseline','candidate'].map(side=>'<div><h4>'+esc(side==='baseline'?'Baseline':'Candidate')+'</h4><div class="sys-qa-cases">'+sysArr(row[side]).map(sysJourneyCase).join('')+'</div></div>').join('')+'</div>':row.kind==='crash'?'<p>'+esc(sysRecordedNum(row.cells))+' declared compatibility cells</p><div class="sys-qa-cases">'+sysArr(row.matrix).map(x=>'<div><span>Producer '+esc(x.producer_variant)+' × consumer '+esc(x.consumer)+' ('+esc(x.consumer_variant)+') · '+esc(x.passed)+'/'+esc(x.cases)+' cases passed</span>'+sysProofVerdict(x.status)+'</div>').join('')+'</div><details><summary>Producer smoke checks</summary><div class="sys-qa-cases">'+sysArr(row.smoke).map(x=>'<div><span>'+esc(x.variant)+' · <code>'+esc(sysSha(x.sha).slice(0,12))+'</code></span>'+sysProofVerdict(x.status)+'</div>').join('')+'</div></details>':row.kind==='security'?'<p>'+esc(sysRecordedNum(row.known_findings))+' known findings · '+esc(row.coverage)+' coverage</p><div class="sys-qa-cases">'+sysArr(row.scanners).map(x=>'<div><span>'+esc(x.name)+' · '+esc(x.findings===null?'Count not verified':sysRecordedNum(x.findings)+' findings')+'</span>'+sysProofVerdict(x.status)+'</div>').join('')+'</div>':
 '<p>'+esc(sysRecordedNum(row.case_count))+' viewport cases per revision</p><div class="sys-qa-browser-grid">'+['baseline','candidate'].map(side=>'<div><h4>'+esc(side==='baseline'?'Baseline':'Candidate')+'</h4><div class="sys-qa-cases">'+sysArr(row[side]).map(c=>'<div><span>'+esc(c.browser)+' '+esc(c.width)+' × '+esc(c.height)+' · '+esc(c.theme)+'</span>'+sysProofVerdict(c.status)+'</div>').join('')+'</div></div>').join('')+'</div>';
 return '<article class="sys-qa-report" data-receipt-status="'+esc(row.status)+'"><div class="sys-qa-report-head"><div><strong>'+esc(sysQaSource[row.source]||'Recorded local observation')+'</strong><span>Attempt #'+esc(row.attempt)+(archived?' · '+esc(sysQaArchiveReason[row.reason]||'Historical'):'')+'</span></div>'+sysProofVerdict(row.status)+'</div>'+info+
 '<details><summary>Evidence references</summary><dl><dt>Checkpoint</dt><dd><code>'+esc(sysSha(row.head))+'</code></dd><dt>Baseline</dt><dd><code>'+esc(sysSha(row.base))+'</code></dd><dt>Receipt SHA-256</dt><dd><code>'+esc(sysSha(row.receipt_sha256))+'</code></dd><dt>Approved manifest SHA-256</dt><dd><code>'+esc(sysSha(row.manifest_sha256))+'</code></dd>'+(row.report_sha256?'<dt>Native report SHA-256</dt><dd><code>'+esc(sysSha(row.report_sha256))+'</code></dd>':'')+(['browser','journey'].includes(row.kind)?'<dt>Candidate screenshot digests</dt><dd>'+sysArr(row.candidate).filter(c=>c.screenshot_sha256).map(c=>'<code>'+esc(sysSha(c.screenshot_sha256))+'</code>').join('')+'</dd>':'')+'</dl><a class="sys-external" href="/review/'+Number(row.attempt)+'" target="_blank" rel="noopener">Open exact attempt review '+sysI('arrow-right',16)+'</a></details></article>';
}
function sysJourneySection(journey,visual){
 const ready=journey&&journey.head===visual.head&&journey.registration_digest===visual.registration_digest;
 if(!ready)return '<section class="sys-journey-section"><h3>Human Simulator</h3><div class="sys-verification-empty"><h3>Journey records unavailable</h3></div></section>';
 const rows=sysArr(journey.current),archive=sysArr(journey.archive),check=sysArr(journey.checkpoints).find(x=>x.head===journey.head),excluded=(journey.excluded_unbound||0)+(journey.excluded_registration||0)+(journey.excluded_invalid||0);
 const collect='bin/agent-hq qa collect '+(check?Number(check.attempt):'ATTEMPT_ID')+' journey QA_MANIFEST.json --sha256 REVIEWED_SHA256 --output NEW_DIRECTORY --allow-execute';
 return '<section class="sys-journey-section"><h3>Human Simulator</h3>'+(rows.length?'<div class="sys-qa-report-list">'+rows.map(r=>sysQaRecord(r)).join('')+'</div>':'<div class="sys-verification-empty"><h3>No current journey receipt</h3><p>Ask your agent to run a reviewed browser scenario for the current commit. The first failing step and the comparison with the previous version will appear here.</p></div>')+(archive.length?'<details class="sys-qa-archive"><summary>Archived journey receipts ('+archive.length+')</summary><div class="sys-qa-report-list">'+archive.map(r=>sysQaRecord(r,true)).join('')+'</div></details>':'')+(excluded||journey.history_truncated?'<p class="muted">History limited · unavailable receipts excluded.</p>':'')+'<details class="sys-verification-guide"><summary>Run reviewed journey (CLI)</summary>'+sysCode(collect,'Terminal')+'<p class="muted">Supplemental unless an exact journey requirement and binding are declared. Local static browser only.</p></details></section>';
}
const sysVerificationSelections=new Map();
class VerificationProject extends HTMLElement{
 connectedCallback(){
  this.kind=this.getAttribute('kind');this.settings=sysVerificationKinds[this.kind];this.seq=0;
  this.projects=sysArr(S?.projects).filter(p=>p.scope_token);
  const pref=typeof pickerPrefs==='function'?pickerPrefs():{},remembered=sysVerificationSelections.get(this.kind);
  this.generation=typeof pickerSelection==='number'?pickerSelection:null;
  const rememberedProject=remembered?.store===S?.project_picker_scope&&remembered?.generation===this.generation?this.projects.find(p=>p.id===remembered.id&&p.scope_token===remembered.token):null;
  const active=!pref.lost&&this.projects.find(p=>p.scope_token===pref.activeToken);
  this.global=!!active;
  const p=pref.lost?null:(active||rememberedProject);
  this.innerHTML='<section class="sys-sheet sys-verification-context"><div class="sys-sheet-head"><div><h2>Project verification</h2><p>'+esc(this.settings.description)+'</p></div><button class="btn" type="button" data-verification-refresh>Refresh source</button></div><label class="sys-filter-label sys-verification-picker"><span class="sys-qa-project-label">Project</span><select data-verification-project data-hq-picker data-hq-projects data-hq-label="Verification project"><option value="">Choose project</option>'+this.projects.map(x=>'<option value="'+esc(x.id)+'" data-project-token="'+esc(x.scope_token)+'">'+esc(x.name)+'</option>').join('')+'</select></label><div data-verification-source aria-live="polite"></div></section>';
  this.select=this.querySelector('select');this.select.value=p?String(p.id):'';
  if(this.global){this.select.closest('label').hidden=true;this.select.closest('label').style.display='none';this.select.closest('label').after(document.createTextNode('Active project · '+p.name));this.select.disabled=true;this.select.dataset.hqLabel='Active global project';sysVerificationSelections.delete(this.kind)}
  this.select.onchange=()=>this.load();
  this.querySelector('[data-verification-refresh]').onclick=()=>this.load();
  this.load()
 }
 disconnectedCallback(){this.seq++}
 async load(){
  const seq=++this.seq,p=this.projects.find(x=>String(x.id)===this.select.value),slot=this.querySelector('[data-verification-source]');
  if(!p){sysVerificationSelections.delete(this.kind);slot.innerHTML='<div class="sys-verification-empty"><h3>Choose a project</h3></div>';return}
  if(!this.global)sysVerificationSelections.set(this.kind,{id:p.id,token:p.scope_token,store:S?.project_picker_scope,generation:this.generation});
  slot.textContent='Checking current committed source…';
  const store=S?.project_picker_scope,generation=this.generation;
  const current=()=>this.isConnected&&seq===this.seq&&this.select.value===String(p.id)&&S?.project_picker_scope===store&&(typeof pickerSelection!=='number'||pickerSelection===generation)&&S?.projects.some(x=>x.id===p.id&&x.scope_token===p.scope_token);
  const report=async(kind)=>{try{const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-AgentHQ':'1'},body:JSON.stringify({action:'p3_qa_reports',project_id:p.id,project_token:p.scope_token,kind})}),r=await response.json();return response.ok&&r.project_id===p.id&&r.mode==='local_read_only'&&r.supplemental===true&&sysSha(r.registration_digest).length===64?r:null}catch(_){return null}};
  const [result,journey]=await Promise.all([report(this.settings.kind),this.kind==='visual'?report('journey'):Promise.resolve(null)]);
  if(!current())return;
  if(!result){slot.innerHTML='<div class="sys-verification-empty"><h3>Project report unavailable</h3><p>Check that the project folder still exists and Git can read its current commit. If it moved, update its registration in Projects, then refresh source.</p></div>';return}
  const head=sysSha(result.head),reports=sysArr(result.current),archived=sysArr(result.archive),checkpoints=sysArr(result.checkpoints),selected=checkpoints.find(x=>x.head===head);
  const command='bin/agent-hq qa collect '+(selected?Number(selected.attempt):'ATTEMPT_ID')+' '+this.settings.kind+' QA_MANIFEST.json --sha256 REVIEWED_SHA256 --output NEW_DIRECTORY --allow-execute';
  const excluded=(result.excluded_unbound||0)+(result.excluded_registration||0)+(result.excluded_invalid||0);
  slot.innerHTML='<div class="sys-verification-meta sys-qa-current"><span>Current commit · committed HEAD only</span><code>'+esc(head||'Committed source unavailable')+'</code></div>'+
   (reports.length?'<div class="sys-qa-report-list"><h3>Current project reports</h3>'+reports.map(r=>sysQaRecord(r)).join('')+'</div>':'<div class="sys-verification-empty"><h3>No project report recorded</h3><p>No bound receipt for this registration and current committed SHA.</p></div>')+
   '<p class="sys-section-note muted">Supplemental QA receipts. Not an Evidence Gate verdict, release authorization or deployed/physical-device proof.</p>'+
   (result.history_truncated||excluded?'<p class="sys-note">'+esc(result.history_truncated?'History is bounded. Older reports may not be shown. ':'')+esc(excluded?excluded+' unbound, stale-registration or invalid records excluded.':'')+'</p>':'')+
   (archived.length?'<details class="sys-qa-archive"><summary>Archived project reports ('+archived.length+')</summary><div class="sys-qa-report-list">'+archived.map(r=>sysQaRecord(r,true)).join('')+'</div></details>':'')+
   (this.kind==='visual'?sysJourneySection(journey,result):'')+
   '<details class="sys-verification-guide"><summary>Run on this project (CLI)</summary><p>'+esc(this.settings.guide)+'</p>'+(checkpoints.length?'<div class="sys-qa-checkpoints">'+checkpoints.map(x=>'<span>Attempt #'+esc(x.attempt)+' · <code>'+esc(sysSha(x.head))+'</code>'+esc(x.head===head?' · current commit':' · other checkpoint')+'</span>').join('')+'</div>':'<p>Create and submit a mission checkpoint first.</p>')+sysCode(command,'Terminal')+'<p class="muted">Review the exact manifest before passing its SHA-256 and explicit execution permission. This panel does not execute checks. A browser receipt cannot bind the native gate.</p></details>';
 }
}
class VerificationExample extends HTMLElement{
 connectedCallback(){
  const kind=this.getAttribute('kind');this.innerHTML='<details class="sys-sheet sys-verification-archive"><summary>Archived example</summary><div data-archived-report></div></details>';
  const details=this.querySelector('details'),slot=this.querySelector('[data-archived-report]');
  details.addEventListener('toggle',()=>{if(details.open){if(!slot.children.length)slot.innerHTML=sysVerificationKinds[kind].example()}else slot.replaceChildren()})
 }
}
customElements.define('hq-verification-project',VerificationProject);
customElements.define('hq-verification-example',VerificationExample);
function sysVerificationPage(kind){
 const c=sysVerificationKinds[kind];
 return '<section class="sys-page '+c.cls+'">'+sysHead('Tools',c.title,'','')+'<hq-verification-project kind="'+kind+'"></hq-verification-project>'+
  (kind==='security'?'<div class="sys-sheet"><div class="sys-sheet-head"><div><h2>Local scanner availability</h2><p>PATH only · scan and database unverified.</p></div>'+sysNav('All tool access','Access')+'</div>'+sysScannerInventory()+'</div>':'')+
  '<hq-verification-example kind="'+kind+'"></hq-verification-example></section>'
}
function CrashLab(){return sysVerificationPage('crash')}
function SecurityGate(){return sysVerificationPage('security')}
function VisualProof(){return sysVerificationPage('visual')}
function sysOptionalInventory({includeMcp=true}={}){
  const toolchain=sysToolchain(), pins=sysArr(toolchain.mcp_pins), mcp=sysBundled()?.mcp;
  return `<div class="sys-sheet sys-toolchain-access"><div class="sys-sheet-head"><div><h2>Optional local tools</h2><p>Detection and pins only.</p></div>${sysTag('neutral','Read-only inventory')}</div>
    ${sysAccessRow('check','Node.js runtime','Required for optional Visual Proof and browser MCP packages.',sysToolDetected(toolchain.node_detected))}${sysScannerInventory()}
    ${includeMcp?`<div class="sys-split-head"><div><h3>Browser MCP package pins</h3><p class="sys-sub">Not installed or connected status.</p></div>${sysTag('neutral',pins.length+' pins')}</div>
    ${pins.length?`<div class="sys-table-wrap"><table class="sys-proof-table sys-mcp-table"><thead><tr><th scope="col">Package</th><th scope="col">Pin / license</th><th scope="col">Recorded synthetic smoke</th></tr></thead><tbody>${pins.map(pin=>{const record=pin.name==='@playwright/mcp'?mcp?.playwright_mcp:pin.name==='chrome-devtools-mcp'?mcp?.chrome_devtools_mcp:null;return `<tr><th scope="row"><code>${esc(pin.name)}</code></th><td>${esc(pin.version||'Not recorded')}<br><small>${esc(pin.license||'License not recorded')}</small></td><td><div class="sys-proof-cell">${sysProofVerdict(record?.browser_interaction)}<span>${esc(sysMeasured(record?.tools_listed)?sysRecordedNum(record.tools_listed)+' listed tools':'Tool count not recorded')}</span><small>${esc(record?.version?'Recorded version '+record.version:'Version not recorded')}</small></div></td></tr>`;}).join('')}</tbody></table></div>`:sysEmpty('No MCP pins available','The optional package inventory was not returned by the local API.','squares-four')}
    <div class="sys-footnote">${sysI('warning',16)} ${mcp?'Smoke evidence comes from a bundled synthetic run, not this installation. '+(mcp.protocol?'Protocol '+esc(mcp.protocol)+'. ':'')+(sysMeasured(mcp.model_calls)?esc(sysRecordedNum(mcp.model_calls))+' recorded model calls.':'Model call count not recorded.'):'No bundled MCP smoke evidence.'} Authentication, current connections and user browser/profile access remain unverified.</div>`:''}
    <div class="sys-toolchain-links">${sysNav('Security Gate','Security Gate')}${sysNav('Visual Proof','Visual Proof')}</div></div>`;
}

/* Static UI actions only; never execute copied code, issue network requests or read a path. */
document.addEventListener('click',e=>{
  if(e.target.closest('[data-system-pins]')){const p=document.querySelector('#sys-project-pins');p?.scrollIntoView({block:'start'});const select=p?.querySelector('[data-r-project]'),trigger=select?.nextElementSibling;(trigger?.classList.contains('hq-picker-trigger')?trigger:select)?.focus({preventScroll:true});return;}
  const copy=e.target.closest('[data-system-copy]');
  if(copy){const content=copy.closest('.sys-code')?.querySelector('pre');if(!content)return;const text=content.textContent;const select=()=>{const sel=getSelection(),range=document.createRange();range.selectNodeContents(content);sel?.removeAllRanges();sel?.addRange(range);toast('Select and copy the text')};if(navigator.clipboard?.writeText)navigator.clipboard.writeText(text).then(()=>toast('Copied')).catch(select);else select();return}
  if(e.target.closest('[data-system-back-skills]')){const active=document.querySelector('.sys-skill-button.on');document.querySelector('#sys-skill-list')?.scrollIntoView({block:'start'});active?.focus({preventScroll:true});return}
  const button=e.target.closest('[data-agent-filter],[data-journal-filter],[data-tool-filter],[data-system-skill],[data-crash-index]');if(!button)return;
  const attr=['data-agent-filter','data-journal-filter','data-tool-filter','data-system-skill','data-crash-index'].find(name=>button.hasAttribute(name));const val=button.getAttribute(attr);
  if(button.hasAttribute('data-agent-filter')){agentFilter=button.dataset.agentFilter;sysAgentProject=''}
  else if(button.hasAttribute('data-journal-filter'))jk=button.dataset.journalFilter;
  else if(button.hasAttribute('data-tool-filter'))sysToolFilter=button.dataset.toolFilter;
  else if(button.hasAttribute('data-system-skill')){sysSelectSkill(button);return}
  else if(button.hasAttribute('data-crash-index')){
    sysCrashChoice=Number(button.dataset.crashIndex);
    const archived=button.closest('[data-archived-report]');
    if(archived){archived.innerHTML=sysCrashExample();archived.querySelector('[data-crash-index="'+sysCrashChoice+'"]')?.focus({preventScroll:true});return}
  }
  render();
  [...document.querySelectorAll('['+attr+']')].find(el=>el.getAttribute(attr)===val)?.focus({preventScroll:true});
});
document.addEventListener('change',e=>{
  if(e.target.id==='sys-agent-project'){sysAgentProject=e.target.value;render()}
  if(e.target.id==='sys-journal-project'){if(journalScope().global)return;const id=e.target.value;journalSelectLocal(id,sysArr(S.projects).find(p=>String(p.id)===id)?.scope_token);render()}
});
