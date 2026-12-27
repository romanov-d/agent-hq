"""Synthetic owner-controlled runtime trees, no downloaded executable."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from agenthq import bundled_git as bg, proof, crash_lab, runner, core, workspace_snapshot
from demo import mission_demo, crash_lab_fixture


class BundleTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(prefix='hq-git-runtime-test-');self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve();self.engine=self.root/'engine';self.engine.mkdir(mode=0o700)
        self.runtime=self.engine/'runtime';self.git=self.runtime/'git';self.manifest=self.runtime/'git-manifest.json'
        self.root_patch=patch.object(bg,'_ROOT',self.engine);self.root_patch.start();self.addCleanup(self.root_patch.stop)
        bg._CACHE=None;bg._REQUIRED=False
        self.addCleanup(lambda:setattr(bg,"_CACHE",None));self.addCleanup(lambda:setattr(bg,"_REQUIRED",False))

    def fixture(self,delegate=False):
        self.git.mkdir(mode=0o700,parents=True)
        for d in ('bin','libexec/git-core','share/git-core/templates'):
            (self.git/d).mkdir(mode=0o700,parents=True)
        git_binary=Path(shutil.which('git') or proof._GIT).resolve()
        script=('#!'+sys.executable+'\nimport os,sys,json\n')
        if delegate:
            # Only the already installed and explicitly discovered local Git;
            # no vendor executable is involved in this synthetic regression.
            script+=f"os.execv({str(git_binary)!r},[{str(git_binary)!r},*sys.argv[1:]])\n"
        else:
            script+="print(json.dumps({'argv':sys.argv[1:],'exec_path':os.environ.get('GIT_EXEC_PATH'),'templates':os.environ.get('GIT_TEMPLATE_DIR'),'config':os.environ.get('GIT_CONFIG_NOSYSTEM'),'protocol':os.environ.get('GIT_ALLOW_PROTOCOL'),'ambient':os.environ.get('GIT_CONFIG_COUNT'),'path':os.environ.get('PATH')}))\n"
        for path,text,mode in (('bin/git',script,0o755),('libexec/git-core/git','fixture helper\n',0o755),
                               ('share/git-core/templates/description','fixture\n',0o644),
                               ('share/git-core/templates/local-note','fixture\n',0o600)):
            f=self.git/path;f.write_text(text);f.chmod(mode)
        (self.git/'libexec/git-core/git-version').symlink_to('git')
        self.document=self.inventory();self.save()

    def inventory(self):
        dirs=[];files=[]
        for p in sorted(self.git.rglob('*')):
            rel=p.relative_to(self.git).as_posix()
            if p.is_symlink():files.append({'path':rel,'kind':'symlink','target':os.readlink(p)})
            elif p.is_dir():dirs.append(rel)
            else:
                body=p.read_bytes()
                files.append({'path':rel,'kind':'file','size':len(body),'mode':format(p.stat().st_mode&0o7777,'04o'),
                              'sha256':hashlib.sha256(body).hexdigest()})
        return dict(schema=1,kind='agenthq-bundled-git/1',platform=sys.platform,architecture=bg._arch(),
                    binary='bin/git',exec_path='libexec/git-core',templates='share/git-core/templates',
                    files=files,directories=dirs)

    def save(self,doc=None):
        self.manifest.write_text(json.dumps(doc or self.document));self.manifest.chmod(0o600)

    def test_source_mode_no_environment_or_path_override(self):
        with patch.dict(os.environ,{'GIT_EXEC_PATH':str(self.root),'AGENTHQ_GIT':str(self.root/'fake')}):
            self.assertIsNone(bg.resolve())
            self.assertEqual(proof._git_argv('version')[0],proof._GIT)
            self.assertNotIn('GIT_EXEC_PATH',proof._env(str(self.root)))

    def test_valid_manifest_real_fixture_process_all_narrow_dispatch_paths(self):
        self.fixture()
        spec=bg.resolve();self.assertEqual(spec.binary,str(self.git/'bin/git'));self.assertEqual(spec.exec_path,str(self.git/'libexec/git-core'))
        env=proof._env(str(self.root));env.update(GIT_EXEC_PATH='/untrusted',GIT_TEMPLATE_DIR='/untrusted',GIT_CONFIG_COUNT='1')
        hostile={'DYLD_INSERT_LIBRARIES':'fixture','LD_PRELOAD':'fixture','LD_LIBRARY_PATH':'fixture','BASH_ENV':'fixture','ENV':'fixture','OPENAI_API_KEY':'fixture','HTTP_PROXY':'fixture','HTTPS_PROXY':'fixture'}
        clean=bg.environment(dict(env,**hostile),spec)
        self.assertTrue(set(hostile).isdisjoint(clean));self.assertEqual(clean['HOME'],str(self.root))
        out=json.loads(proof._git(self.root,env,'rev-parse','--version'))
        self.assertEqual(out['argv'][-2:],['rev-parse','--version']);self.assertEqual(out['exec_path'],spec.exec_path)
        self.assertEqual(out['templates'],spec.templates);self.assertEqual(out['config'],'1')
        self.assertEqual(out['protocol'],'');self.assertIsNone(out['ambient'])
        self.assertEqual(out['path'],str(self.git/'bin')+os.pathsep+os.defpath)
        out=json.loads(crash_lab._git(self.root,crash_lab._env(self.root),proof._Budget(),'version'))
        self.assertEqual(out['exec_path'],spec.exec_path)
        out=json.loads(runner._git(self.root,'version'));self.assertEqual(out['exec_path'],spec.exec_path)
        out=json.loads(mission_demo.git(self.root,'version'));self.assertEqual(out['exec_path'],spec.exec_path)
        out=json.loads(crash_lab_fixture._git(self.root,'version'));self.assertEqual(out['exec_path'],spec.exec_path)
        out=json.loads(workspace_snapshot._git(self.root,proof._Budget(),'version'));self.assertEqual(out['exec_path'],spec.exec_path)

    def test_cache_does_not_skip_binary_and_changed_helper_hash(self):
        self.fixture();bg.resolve()
        real=bg._open_read;seen=[]
        def watch(path,*a,**kw):
            seen.append(path);return real(path,*a,**kw)
        with patch.object(bg,'_open_read',side_effect=watch):
            bg.resolve()
        self.assertIn(self.git/'bin/git',seen);self.assertNotIn(self.git/'libexec/git-core/git',seen)
        p=self.git/'libexec/git-core/git';old=p.stat();p.write_bytes(b'X'+p.read_bytes()[1:])
        os.utime(p,ns=(old.st_atime_ns,old.st_mtime_ns))
        with self.assertRaisesRegex(bg.BundleError,'SHA-256'):bg.resolve()

    def test_binary_tamper_even_original_size_and_mtime(self):
        self.fixture();bg.resolve();p=self.git/'bin/git';old=p.stat()
        p.write_bytes(b'X'+p.read_bytes()[1:]);os.utime(p,ns=(old.st_atime_ns,old.st_mtime_ns))
        with self.assertRaises(bg.BundleError):bg.resolve()
        with self.assertRaises(proof.ProofError):proof._git_argv('version')
        with self.assertRaises(crash_lab.CrashLabError):crash_lab._git(self.root,crash_lab._env(self.root),proof._Budget(),'version')
        with self.assertRaises(runner.RunnerError):runner._git(self.root,'version')

    def test_unlisted_file_hardlink_and_writable_file(self):
        self.fixture();p=self.git/'libexec/git-core/unlisted';p.write_text('fixture')
        with self.assertRaises(bg.BundleError):bg.resolve()
        p.unlink();binary=self.git/'bin/git';binary.chmod(0o777)
        with self.assertRaises(bg.BundleError):bg.resolve()
        binary.chmod(0o755);os.link(binary,self.root/'borrowed')
        with self.assertRaises(bg.BundleError):bg.resolve()

    def test_alias_escape_unknown_chain_and_target_type_denied(self):
        self.fixture();alias=self.git/'libexec/git-core/git-version'
        for target in ('../../bin/git','/usr/bin/git','not-listed','git-version'):
            with self.subTest(target=target):
                alias.unlink();alias.symlink_to(target);self.save(self.inventory())
                with self.assertRaises(bg.BundleError):bg.resolve()
        alias.unlink();alias.symlink_to('git');self.save(self.inventory())
        self.assertIsNotNone(bg.resolve())

    def test_manifest_replacement_link_and_runtime_directory_link_denied(self):
        self.fixture();data=self.manifest.read_text();self.manifest.unlink()
        elsewhere=self.root/'manifest';elsewhere.write_text(data);self.manifest.symlink_to(elsewhere)
        with self.assertRaises(bg.BundleError):bg.resolve()
        self.manifest.unlink();self.save()
        actual=self.root/'runtime-moved';self.runtime.rename(actual);self.runtime.symlink_to(actual)
        with self.assertRaises(bg.BundleError):bg.resolve()

    def test_manifest_fields_path_traversal_duplicates_and_bad_platform_denied(self):
        self.fixture()
        for field,value in [('binary','../git'),('exec_path','bin'),('platform','different'),('architecture','other')]:
            bad=copy.deepcopy(self.document);bad[field]=value;self.save(bad)
            with self.assertRaises(bg.BundleError):bg.resolve()
        bad=copy.deepcopy(self.document);bad['files']+=bad['files'][:1];self.save(bad)
        with self.assertRaises(bg.BundleError):bg.resolve()
        self.save();self.manifest.write_text(self.manifest.read_text().replace('"schema": 1','"schema": 1, "schema": 1'))
        with self.assertRaises(bg.BundleError):bg.resolve()

    def test_writable_root_ancestor_and_partial_runtime_deny(self):
        self.fixture();self.root.chmod(0o777)
        try:
            with self.assertRaises(bg.BundleError):bg.resolve()
        finally:self.root.chmod(0o700)
        self.manifest.unlink()
        with self.assertRaises(bg.BundleError):bg.resolve()

    def test_file_link_and_symlink_parent_denied(self):
        self.fixture();binary=self.git/'bin/git';other=self.root/'untrusted';other.write_bytes(binary.read_bytes());other.chmod(0o755)
        binary.unlink();binary.symlink_to(other)
        with self.assertRaises(bg.BundleError):bg.resolve()
        binary.unlink();binary.write_bytes(other.read_bytes());binary.chmod(0o755);self.save(self.inventory())
        directory=self.git/'bin';actual=self.root/'bin-moved';directory.rename(actual);directory.symlink_to(actual)
        with self.assertRaises(bg.BundleError):bg.resolve()

    def test_real_local_git_fixture_delegation_without_ambient_path(self):
        self.fixture(delegate=True)
        repo=self.root/'fixture-repo';repo.mkdir()
        self.assertEqual(mission_demo.git(repo,'init','-q'),'')
        self.assertEqual(mission_demo.git(repo,'rev-parse','--show-toplevel'),str(repo))
        self.assertEqual(proof._git(repo,proof._env(str(self.root)),'rev-parse','--show-toplevel'),os.fsencode(repo)+b'\n')
        self.assertEqual(crash_lab._git(repo,crash_lab._env(self.root),proof._Budget(),'rev-parse','--show-toplevel'),os.fsencode(repo)+b'\n')

    def test_packaged_entry_gate_requires_runtime_and_latches_disappearance(self):
        self.assertIsNone(bg.resolve())
        with self.assertRaisesRegex(bg.BundleError,'required bundled'):bg.require_runtime()
        self.fixture();self.assertIsNotNone(bg.require_runtime())
        shutil.rmtree(self.runtime)
        with self.assertRaisesRegex(bg.BundleError,'required bundled'):bg.resolve()
        with self.assertRaises(proof.ProofError):proof._git_argv('version')

    def test_platform_gate_and_positive_minimum_environment(self):
        self.fixture()
        with patch.object(bg.sys,'platform','win32'):
            with self.assertRaisesRegex(bg.BundleError,'unsupported bundled'):bg.resolve()
        spec=bg.resolve()
        env={'HOME':str(self.root),'TMPDIR':str(self.root),'LC_ALL':'C','LANG':'C',
             'GIT_EXEC_PATH':'/external','GIT_CONFIG_COUNT':'1','SSH_AUTH_SOCK':'fixture','PYTHONPATH':'fixture',
             'DYLD_INSERT_LIBRARIES':'fixture','LD_PRELOAD':'fixture','BASH_ENV':'fixture','HTTPS_PROXY':'fixture',
             'OPENAI_API_KEY':'fixture','PATH':'/untrusted'}
        clean=bg.environment(env,spec)
        expected={'HOME','TMPDIR','LC_ALL','LANG','PATH','GIT_EXEC_PATH','GIT_TEMPLATE_DIR','GIT_CONFIG_NOSYSTEM',
                  'GIT_CONFIG_SYSTEM','GIT_CONFIG_GLOBAL','GIT_NO_REPLACE_OBJECTS','GIT_TERMINAL_PROMPT',
                  'GIT_OPTIONAL_LOCKS','GIT_ALLOW_PROTOCOL','GIT_NO_LAZY_FETCH'}
        self.assertEqual(set(clean),expected)
        self.assertIs(bg.environment(env,None),env)
