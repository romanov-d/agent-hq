"""Local dashboard boundary for inert, scoped rule edits. No execution/activation."""
from . import artifact_workbench, community_registry, project_picker, registry, rule_library as lib, rule_guidance, stack_detection

_SCOPE={'action','project_id','project_token'}
_READ={
 'rule_library_list':(), 'rule_library_draft':('draft_id',), 'rule_library_version':('rule_id','version'),
 'rule_library_diff':('draft_id',), 'rule_library_preview':('draft_id','expected_revision'),
 'rule_library_inspect_import':('bundle_json',), 'rule_library_export':('rule_id','version'),
 'stack_detect':('commit_sha','manual_override'),
 'rule_library_guidance_preview':('rule_id','version','expected_digest','commit_sha'),
}
_WRITE={
 'rule_library_create':('rule_id','kind','version','license','files'),
 'rule_library_stack_fork':('commit_sha','manual_override','detection_digest','selection_review_digest','template_id','template_digest','rule_id','version'),
 'rule_library_guidance_export':('rule_id','version','expected_digest','commit_sha','reviewed_digest'),
 'rule_library_edit':('draft_id','expected_revision','files'),
 'rule_library_fork':('source','ref','source_version','expected_digest','rule_id','version'),
 'rule_library_import':('bundle_json','reviewed_digest'),
 'rule_library_publish':('draft_id','expected_revision','reviewed_digest'),
 'rule_library_archive_draft':('draft_id','expected_revision'),
 'rule_library_archive_version':('rule_id','version','expected_digest'),
}
ACTIONS=frozenset(_READ)|frozenset(_WRITE)

def _bundle(text):
    if type(text) is not str: raise ValueError('Expected JSON text')
    try: return lib._decode(text.encode('utf-8'))
    except UnicodeError: raise ValueError('Invalid UTF-8 bundle') from None

def action(conn,a):
    name=a.get('action')
    if name not in ACTIONS: raise ValueError('Unknown rule library action')
    mut=name in _WRITE;fields=(_WRITE if mut else _READ)[name]
    if set(a)!=_SCOPE|set(fields)|({'confirm'} if mut else set()): raise ValueError('Unexpected rule library fields')
    if mut and a['confirm'] is not True: raise ValueError('Explicit local confirmation required')
    pid=a['project_id'];token=a['project_token'];project_picker.require_scope(conn,pid,token)
    args=[a[k] for k in fields];base=(conn,pid,token)
    if name=='rule_library_list':
        data=lib.list_library(*base)
        community=community_registry.list_packages(*base)['packages']
        data['community_skills']=[{key:x[key] for key in ('ref','version','manifest_digest','license','name')} for x in community if x['kind']=='skill' and x['state']=='reviewed' and x['integrity_verified']]
        budget=artifact_workbench._budget()
        try: root,_=artifact_workbench._scope(*base,budget);head=artifact_workbench._head(root,budget)
        except ValueError: head=None
        data.update(licenses=sorted(lib.LICENSES),stack_ids=sorted(stack_detection.PACKS),head_commit=head)
    elif name=='rule_library_draft': data=lib.inspect_draft(*base,*args)
    elif name=='rule_library_version': data=lib.inspect_version(*base,*args)
    elif name=='rule_library_diff': data=lib.diff_draft(*base,*args)
    elif name=='rule_library_preview': data=lib.preview_publish(*base,*args)
    elif name=='rule_library_inspect_import': data=lib.inspect_import(_bundle(args[0]))
    elif name=='rule_library_export': data={'bundle':lib.export_version(*base,*args)}
    elif name=='stack_detect': data=rule_guidance.stack_report(*base,*args)
    elif name=='rule_library_stack_fork': data=rule_guidance.fork_stack_template(*base,*args,allow_fork=True)
    elif name=='rule_library_guidance_preview': data=rule_guidance.preview_export(*base,*args)
    elif name=='rule_library_guidance_export': data=rule_guidance.export_guidance(*base,*args,allow_export=True)
    elif name=='rule_library_create': data=lib.create_draft(*base,*args,allow_create=True)
    elif name=='rule_library_edit': data=lib.edit_draft(*base,*args,allow_edit=True)
    elif name=='rule_library_import': data=lib.import_draft(*base,_bundle(args[0]),args[1],allow_import=True)
    elif name=='rule_library_publish': data=lib.publish(*base,*args,allow_publish=True)
    elif name=='rule_library_archive_draft': data=lib.archive_draft(*base,*args,allow_archive=True)
    elif name=='rule_library_archive_version': data=lib.archive_version(*base,*args,allow_archive=True)
    elif name=='rule_library_fork':
        source,ref,source_ver,digest,rid,ver=args
        if source=='bundled':
            item=registry.catalog().get(ref) if type(ref) is str else None
            if not item or item['version']!=source_ver: raise ValueError('Bundled version changed')
            data=lib.fork_bundled(*base,ref,digest,rid,ver,allow_fork=True)
        elif source=='community': data=lib.fork_community(*base,ref,source_ver,digest,rid,ver,allow_fork=True)
        elif source=='library': data=lib.fork_version(*base,ref,source_ver,digest,rid,ver,allow_fork=True)
        elif source=='template':
            if source_ver not in (None,'1.0.0'): raise ValueError('Template version changed')
            data=lib.create_template_draft(*base,ref,digest,rid,ver,allow_create=True)
        else: raise ValueError('Unsupported fork source')
    else: raise ValueError('Unknown rule library action')
    return {'project_id':pid,**{k:v for k,v in data.items() if k not in ('scope_digest','store_digest','scope_token')}}
