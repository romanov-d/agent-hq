"""Conservative committed-manifest stack suggestions; never activates rules/tools."""
import hashlib
import json
from pathlib import PurePosixPath
import re

from . import artifact_workbench as git

MAX_MANIFESTS=96
MAX_FILE=64*1024
MAX_TOTAL=512*1024
MANIFESTS=frozenset(('package.json','package-lock.json','pnpm-lock.yaml','pnpm-workspace.yaml','yarn.lock','bun.lock','bun.lockb',
    'pyproject.toml','requirements.txt','Pipfile','poetry.lock','uv.lock','Cargo.toml','Cargo.lock','go.mod','go.sum',
    'pubspec.yaml','pubspec.lock','app.json','Package.swift','Podfile','Podfile.lock','build.gradle','build.gradle.kts',
    'settings.gradle','settings.gradle.kts','pom.xml','tauri.conf.json','manifest.json','composer.json','Gemfile','Gemfile.lock',
    'Dockerfile','docker-compose.yml','docker-compose.yaml','compose.yml','compose.yaml','terraform.lock.hcl','.terraform.lock.hcl',
    'CMakeLists.txt'))
LOCKS=frozenset(('package-lock.json','pnpm-lock.yaml','yarn.lock','bun.lock','bun.lockb','poetry.lock','uv.lock','Cargo.lock',
                 'go.sum','pubspec.lock','Podfile.lock','Gemfile.lock','terraform.lock.hcl','.terraform.lock.hcl'))
EXCLUDED=frozenset(('node_modules','vendor','dist','build','.next','.git','target','Pods','.venv','venv','__pycache__'))
PACKS={
    'node':'web-platform','react':'web-app','nextjs':'web-app','vue':'web-app','svelte':'web-app','angular':'web-app',
    'node-api':'backend-api','nestjs':'backend-api','python':'python-project','fastapi':'backend-api','django':'backend-api','flask':'backend-api',
    'rust':'rust-project','rust-api':'backend-api','rust-cli':'cli-tool','go':'go-project','go-api':'backend-api',
    'react-native':'mobile-react-native','expo':'mobile-expo','flutter':'mobile-flutter','dart':'mobile-flutter',
    'ios':'mobile-ios','android':'mobile-android','kotlin-multiplatform':'mobile-mixed','swift':'swift-project','macos':'desktop',
    'electron':'desktop','tauri':'desktop','telegram-bot':'telegram-product','telegram-mini-app':'telegram-product',
    'browser-extension':'browser-extension','php':'backend-api','laravel':'backend-api','ruby':'backend-api','rails':'backend-api',
    'jvm':'backend-api','spring':'backend-api','docker':'infra-runbook','terraform':'infra-runbook','cpp':'native-project',
}
FAMILIES={
    'node':'node','react':'node','nextjs':'node','vue':'node','svelte':'node','angular':'node','node-api':'node','nestjs':'node',
    'python':'python','fastapi':'python','django':'python','flask':'python','rust':'rust','rust-api':'rust','rust-cli':'rust',
    'go':'go','go-api':'go','react-native':'mobile-js','expo':'mobile-js','flutter':'dart','dart':'dart','ios':'apple',
    'macos':'apple','swift':'apple','android':'android','kotlin-multiplatform':'kotlin-multiplatform',
    'electron':'desktop-js','tauri':'desktop-rust','telegram-bot':'telegram','telegram-mini-app':'telegram',
    'browser-extension':'extension','php':'php','laravel':'php','ruby':'ruby','rails':'ruby','jvm':'jvm','spring':'jvm',
    'docker':'infra','terraform':'infra','cpp':'native',
}
CORE=['spec-first','architecture-boundary','review-before-done','security-pass']
CONF={'declared':2,'presence':1}


class StackDetectionError(ValueError):
    pass


def need(ok,message):
    if not ok:raise StackDetectionError(message)


def _json(raw):
    def pairs(items):
        result=dict(items);need(len(result)==len(items),'duplicate manifest field');return result
    def reject(_):
        raise StackDetectionError('unsupported manifest constant')
    try:
        doc=json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=reject)
        need(type(doc) is dict,'manifest object required')
        return doc
    except (ValueError,TypeError,UnicodeError,RecursionError,OverflowError):
        raise StackDetectionError('invalid manifest') from None


def _text(raw):
    try:
        value=raw.decode('utf-8','strict')
        need(all(c in '\r\n\t' or c.isprintable() for c in value),'invalid manifest controls')
        return value
    except UnicodeError:
        raise StackDetectionError('invalid manifest text') from None


def _relative_root(path):
    p=PurePosixPath(path)
    if p.name=='project.pbxproj' and p.parent.name.endswith('.xcodeproj'):
        root=str(p.parent.parent)
    else:
        root=str(p.parent)
    return '.' if root=='.' else root


def _eligible(path):
    # Consider exact conventional basenames only, not arbitrary source files.
    p=PurePosixPath(path)
    if any(part in EXCLUDED or part.startswith('.') and part not in ('.terraform.lock.hcl',) for part in p.parts):
        return False
    return p.name in MANIFESTS or (p.name=='project.pbxproj' and p.parent.name.endswith('.xcodeproj'))


def _signals(name,raw):
    """Return exact declared signal labels, not raw commands or manifest values."""
    out=[]
    workspace=False
    def add(stack,signal,confidence='declared'):
        out.append((stack,signal,confidence))
    if name in LOCKS:
        return out,workspace
    if name=='package.json':
        doc=_json(raw)
        dependencies=set()
        for key in ('dependencies','devDependencies','peerDependencies','optionalDependencies'):
            values=doc.get(key,{})
            need(type(values) is dict and all(type(k) is str for k in values),'invalid package dependencies')
            dependencies.update(values)
        workspace=type(doc.get('workspaces')) in (list,dict)
        add('node','package.json')
        matches=(('expo','expo'),('react-native','react-native'),('next','nextjs'),('vue','vue'),('svelte','svelte'),
                 ('@angular/core','angular'),('@nestjs/core','nestjs'),('express','node-api'),('fastify','node-api'),
                 ('electron','electron'),('@tauri-apps/api','tauri'),('@tauri-apps/cli','tauri'),
                 ('telegraf','telegram-bot'),('grammy','telegram-bot'),('node-telegram-bot-api','telegram-bot'),
                 ('@telegram-apps/sdk','telegram-mini-app'),('@tma.js/sdk','telegram-mini-app'))
        for dependency,stack in matches:
            if dependency in dependencies:add(stack,'dependency:'+dependency)
        if 'react' in dependencies and not dependencies.intersection(('react-native','expo','next')):
            add('react','dependency:react')
    elif name=='app.json':
        doc=_json(raw)
        if type(doc.get('expo')) is dict:add('expo','app.json expo configuration')
    elif name=='manifest.json':
        doc=_json(raw)
        if type(doc.get('manifest_version')) is int and doc['manifest_version'] in (2,3) and type(doc.get('name')) is str:
            add('browser-extension','browser manifest version declaration')
    elif name=='tauri.conf.json':
        doc=_json(raw)
        if type(doc.get('build')) is dict and any(type(doc.get(k)) is dict for k in ('app','tauri','bundle')):
            add('tauri','Tauri application/build configuration')
    elif name=='composer.json':
        doc=_json(raw);required=doc.get('require',{})
        need(type(required) is dict,'invalid Composer requirements')
        add('php','composer.json')
        if 'laravel/framework' in required:add('laravel','dependency:laravel/framework')
    else:
        s=_text(raw)
        # Text config parsers are deliberately conservative declaration recognizers,
        # not executable build/config parsers and not claims of installed versions.
        if name in ('pyproject.toml','Pipfile','requirements.txt'):
            add('python',name)
            selected=[]
            if name=='requirements.txt':
                selected=[m.group(1).lower() for line in s.splitlines()
                          for m in [re.match(r'^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]+\])?(?=\s|[<>=!~;]|$)',line)] if m]
            else:
                section=''
                multiline=False
                for line in s.splitlines():
                    m=re.match(r'^\s*\[([A-Za-z0-9_.-]+)\]\s*(?:#.*)?$',line)
                    if m:section=m.group(1);multiline=False;continue
                    if section=='project':
                        if re.match(r'^\s*dependencies\s*=\s*\[',line):multiline=True
                        if multiline:
                            selected.extend(x.lower() for x in re.findall(r'["\']([A-Za-z0-9][A-Za-z0-9._-]*)(?=[<>=!~;\s\["\'])',line))
                            if ']' in line:multiline=False
                    elif section in ('tool.poetry.dependencies','packages','dev-packages'):
                        m=re.match(r'^\s*([a-zA-Z0-9._-]+)\s*=',line)
                        if m:selected.append(m.group(1).lower())
            for dep,stack in (('fastapi','fastapi'),('django','django'),('flask','flask'),('aiogram','telegram-bot'),('python-telegram-bot','telegram-bot')):
                if dep in selected:add(stack,'dependency:'+dep)
        elif name=='Cargo.toml':
            if re.search(r'(?m)^\s*\[(?:package|workspace)\]\s*(?:#.*)?$',s):
                add('rust','Cargo package/workspace declaration')
                workspace=bool(re.search(r'(?m)^\s*\[workspace\]\s*(?:#.*)?$',s))
                section=''
                for line in s.splitlines():
                    m=re.match(r'^\s*\[([a-zA-Z0-9_.-]+)\]\s*(?:#.*)?$',line)
                    if m:section=m.group(1);continue
                    if section not in ('dependencies','workspace.dependencies','dev-dependencies'):continue
                    m=re.match(r'^\s*([a-zA-Z0-9_-]+)\s*=',line)
                    if m:
                        dep=m.group(1)
                        for target,stack in (('tauri','tauri'),('axum','rust-api'),('actix-web','rust-api'),('clap','rust-cli')):
                            if dep==target:add(stack,'dependency:'+dep)
        elif name=='go.mod':
            if re.search(r'(?m)^\s*module\s+\S+',s):add('go','Go module declaration')
            if re.search(r'(?m)^\s*(?:require\s+)?github\.com/(?:gin-gonic/gin|labstack/echo(?:/v\d+)?)\s+v[0-9]',s):
                add('go-api','declared Go web dependency')
        elif name=='pubspec.yaml':
            if re.search(r'(?m)^name:\s*[A-Za-z0-9_-]+',s):
                add('dart','Dart package declaration')
                if re.search(r'(?m)^\s+flutter\s*:\s*(?:#.*)?$',s) and re.search(r'(?m)^\s+sdk\s*:\s*flutter\s*(?:#.*)?$',s):
                    add('flutter','Flutter SDK dependency')
        elif name=='Package.swift':
            if re.search(r'(?m)^\s*//\s*swift-tools-version:',s) and re.search(r'\bPackage\s*\(',s):
                add('swift','SwiftPM manifest')
                if re.search(r'\.iOS\s*\(',s):add('ios','declared iOS platform')
                if re.search(r'\.macOS\s*\(',s):add('macos','declared macOS platform')
        elif name=='Podfile':
            if re.search(r'(?m)^\s*platform\s+:ios\b',s):add('ios','declared CocoaPods iOS platform')
        elif name=='project.pbxproj':
            if 'IPHONEOS_DEPLOYMENT_TARGET' in s or re.search(r'\bSDKROOT\s*=\s*iphoneos\b',s):add('ios','declared Xcode iOS setting')
            if 'MACOSX_DEPLOYMENT_TARGET' in s or re.search(r'\bSDKROOT\s*=\s*macosx\b',s):add('macos','declared Xcode macOS setting')
            if not out:add('swift','Xcode project metadata','presence')
        elif name in ('build.gradle','build.gradle.kts','settings.gradle','settings.gradle.kts'):
            if re.search(r'''(?:id\s*\(?\s*["']com\.android\.(?:application|library)["']|apply\s+plugin:\s*["']com\.android\.(?:application|library)["'])''',s):
                add('android','declared Android Gradle plugin')
            if re.search(r'''(?:id\s*\(?\s*["']org\.jetbrains\.kotlin\.multiplatform["']|kotlin\(\s*["']multiplatform["'])''',s):
                add('kotlin-multiplatform','declared Kotlin multiplatform plugin')
            if not out:add('jvm','Gradle manifest','presence')
            workspace=bool(name.startswith('settings.') and re.search(r'(?m)^\s*include\s*\(',s))
        elif name=='pom.xml':
            need(not re.search(r'<!DOCTYPE|<!ENTITY',s,re.I),'unsupported XML declaration')
            if re.search(r'<project(?:\s|>)',s):
                add('jvm','Maven project declaration')
                if re.search(r'<groupId>\s*org\.springframework\.boot\s*</groupId>',s):
                    add('spring','declared Spring Boot dependency')
        elif name=='Gemfile':
            if re.search(r'(?m)^\s*source\s+["\']https://',s):
                add('ruby','Bundler manifest')
                if re.search(r'''(?m)^\s*gem\s+["']rails["']''',s):add('rails','declared Rails dependency')
        elif name=='pnpm-workspace.yaml':
            workspace=bool(re.search(r'(?m)^packages:\s*',s))
            if workspace:add('node','pnpm workspace declaration')
        elif name=='Dockerfile':
            if re.search(r'(?mi)^\s*FROM\s+\S+',s):add('docker','Dockerfile FROM declaration')
        elif name in ('docker-compose.yml','docker-compose.yaml','compose.yml','compose.yaml'):
            if re.search(r'(?m)^services:\s*',s):add('docker','Compose services declaration')
        elif name=='CMakeLists.txt':
            if re.search(r'(?mi)^\s*cmake_minimum_required\s*\(',s):add('cpp','CMake project metadata')
    return out,workspace


def _families(stacks):
    values=set(stacks)
    # Generic ecosystem manifests accompanying a specialized declared target
    # are not separate unrelated stacks. Explicit multiple source roots still
    # yield independent components.
    if values.intersection({'nextjs','react','vue','svelte','angular','node-api','nestjs','react-native','expo','electron','tauri','telegram-bot','telegram-mini-app'}):
        values.discard('node')
    if values.intersection({'fastapi','django','flask','telegram-bot'}):values.discard('python')
    if values.intersection({'rust-api','rust-cli','tauri'}):values.discard('rust')
    if values.intersection({'ios','macos'}):values.discard('swift')
    if 'flutter' in values:values.discard('dart')
    if 'spring' in values or 'android' in values or 'kotlin-multiplatform' in values:values.discard('jvm')
    if 'laravel' in values:values.discard('php')
    if 'rails' in values:values.discard('ruby')
    if 'go-api' in values:values.discard('go')
    families={FAMILIES[x] for x in values}
    # Infra alongside an application is an adjunct, not by itself a mixed app.
    if len(families)>1:families.discard('infra')
    return families


def _manual(value):
    if value is None:return []
    need(type(value) is list and 1<=len(value)<=16 and all(type(x) is str and x in PACKS for x in value) and
         len(value)==len(set(value)),'invalid explicit manual stack selection')
    return sorted(value)


def detect(conn,project_id,scope_token,commit_sha,*,manual_override=None):
    """Exact tracked manifest observations, no execution, file-system scan or write."""
    manual=_manual(manual_override)
    budget=git._budget();root,identity=git._scope(conn,project_id,scope_token,budget)
    commit=git._commit(root,commit_sha,budget)
    eligible=[];unknown=[];components={};workspace=False;total=0
    for rec in git._tree(root,commit,budget):
        path,mode,kind,oid=rec
        if not _eligible(path):continue
        try:git._safe_path(path)
        except git.ArtifactError:continue
        if mode not in ('100644','100755') or kind!='blob':
            unknown.append({'path':path,'blob_oid':oid,'reason':'not_regular_tracked_manifest'});continue
        eligible.append(rec)
    for rec in sorted(eligible,key=lambda item:item[0])[:MAX_MANIFESTS]:
        path,mode,kind,oid=rec;name=PurePosixPath(path).name;component_root=_relative_root(path)
        c=components.setdefault(component_root,{'root':component_root,'stacks':{},'evidence':[],'workspace_declared':False})
        if name in LOCKS:
            c['evidence'].append({'path':path,'blob_oid':oid,'sha256':None,'signal':'lockfile_presence','confidence':'presence'})
            if 'terraform' in name:c['stacks']['terraform']='presence'
            continue
        if total>=MAX_TOTAL:
            unknown.append({'path':path,'blob_oid':oid,'reason':'aggregate_manifest_budget'});continue
        sha=None
        try:
            raw=git._blob(root,rec,budget,min(MAX_FILE,MAX_TOTAL-total));total+=len(raw)
            sha=hashlib.sha256(raw).hexdigest()
            signals,is_workspace=_signals(name,raw)
            workspace=workspace or is_workspace
            c['workspace_declared']=c['workspace_declared'] or is_workspace
            if not signals:
                unknown.append({'path':path,'blob_oid':oid,'sha256':sha,'reason':'no_supported_stack_declaration'})
            for stack,signal,confidence in signals:
                prior=c['stacks'].get(stack)
                if prior is None or CONF[confidence]>CONF[prior]:c['stacks'][stack]=confidence
                evidence={'path':path,'blob_oid':oid,'sha256':sha,'signal':signal,'confidence':confidence,'stack':stack}
                if evidence not in c['evidence']:c['evidence'].append(evidence)
        except (git.ArtifactError,StackDetectionError,ValueError,UnicodeError):
            unknown.append({'path':path,'blob_oid':oid,'sha256':sha,'reason':'unreadable_invalid_or_over_budget_manifest'})
    observations=[]
    detected=set()
    for c in sorted(components.values(),key=lambda x:x['root']):
        stacks=sorted(c['stacks'])
        detected.update(stacks)
        observations.append({'root':c['root'],'stacks':stacks,'confidence':'declared' if any(v=='declared' for v in c['stacks'].values()) else
                             'presence' if stacks else 'unknown','workspace_declared':c['workspace_declared'],'evidence':c['evidence']})
    identified=[c for c in observations if c['stacks']]
    material=[c for c in identified if not (len(identified)>1 and c['workspace_declared'] and
              set(c['stacks'])<=set(('node','jvm','rust')))]
    families=set().union(*(_families(c['stacks']) for c in (material or identified))) if identified else set()
    if len(families)>1:families.discard('infra')
    monorepo=workspace or len(identified)>1
    classification='unknown' if not detected else 'mixed' if len(families)>1 else 'mono'
    suggested={}
    for c in observations:
        for stack in c['stacks']:
            pack=PACKS[stack]
            item=suggested.setdefault(pack,{'id':pack,'reason':'committed manifest declaration/presence','evidence':[]})
            for ev in c['evidence']:
                if ev.get('stack')==stack or (stack=='terraform' and 'terraform' in ev['path']):
                    if ev not in item['evidence']:item['evidence'].append(ev)
    detected_playbooks=[suggested[k] for k in sorted(suggested)]
    if manual_override is not None:
        # Keep actual observations intact; change only the proposed selection.
        selected={}
        for stack in manual:
            pack=PACKS[stack]
            item=selected.setdefault(pack,{'id':pack,'reason':'explicit manual selection; not detected evidence','evidence':[]})
            item['manual_selected']=True
        suggested=selected
    revision=git._revision(conn,project_id,scope_token,root,identity,commit,budget)
    result=dict(revision,classification=classification,monorepo=monorepo,workspace_declared=workspace,
                detected_stacks=sorted(detected),components=observations,detected_playbooks=detected_playbooks,
                effective_stack_ids=manual if manual_override is not None else sorted(detected),
                suggested_playbooks=[suggested[k] for k in sorted(suggested)],core_suggested_skills=CORE,
                unknowns=unknown[:128],omitted_unknowns=max(0,len(unknown)-128),
                omitted_manifests=max(0,len(eligible)-MAX_MANIFESTS),manifest_bytes_read=total,
                manual_override=None if manual_override is None else {'selected_stacks':manual,'basis':'manual_unverified'},
                installed_versions_verified=False,runtime_verified=False,activation_performed=False,execution_authorized=False)
    result['detection_digest']=hashlib.sha256(json.dumps(result,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
    return result
