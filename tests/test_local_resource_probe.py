"""Real bounded POSIX resource observations, plus false-green rejection fixtures."""
from contextlib import redirect_stdout
import io
import json
import os
import signal
import subprocess
import sys
import unittest
from unittest.mock import patch
from agenthq import local_resource_probe as resource


class ResourceProbeTests(unittest.TestCase):
    def setUp(self):
        self.review=resource.preview()
        self.plan=self.review['plan']
        self.digest=self.review['reviewed_digest']
        self.nonce='f'*32

    def child(self,doc,code=0,stderr=b''):
        return subprocess.CompletedProcess([],code,json.dumps(dict(doc,probe_nonce=self.nonce)).encode(),stderr)

    def test_preview_and_approval_no_launch(self):
        self.assertFalse(self.review['executed'])
        self.assertEqual(self.review,resource.preview())
        self.assertEqual(self.plan['max_anonymous_map_bytes'],64*resource.MIB+4096)
        with patch.object(resource,'_run_one') as launch:
            for options in (dict(reviewed_digest=self.digest),dict(reviewed_digest='a'*64,allow_probe=True),
                            dict(reviewed_digest=self.digest,allow_probe=True,address_space_mib=128),
                            dict(reviewed_digest=self.digest,allow_probe=True,cpu_seconds=True),
                            dict(reviewed_digest=self.digest,allow_probe=True,address_space_mib=1024)):
                with self.assertRaises(ValueError):resource.probe(**options)
            launch.assert_not_called()

    @unittest.skipUnless(hasattr(signal,'SIGXCPU'),'POSIX signal fixture')
    def test_only_exact_cpu_kernel_signal_after_receipt_counts(self):
        good=dict(phase='cpu_ready',soft=1,hard=2)
        self.assertTrue(resource._classify('cpu',self.plan,self.child(good,-signal.SIGXCPU),self.nonce)['enforcement_observed'])
        for child in (self.child(good,0),self.child(good,-signal.SIGKILL),self.child(dict(good,hard=10),-signal.SIGXCPU),
                      self.child(dict(good,soft=True),-signal.SIGXCPU),self.child(good,-signal.SIGXCPU,b'bad')):
            self.assertFalse(resource._classify('cpu',self.plan,child,self.nonce)['enforcement_observed'])
        self.assertFalse(resource._classify('cpu',self.plan,self.child(good,-signal.SIGXCPU),'wrong')['enforcement_observed'])

    def test_memory_exact_caps_and_positive_negative_controls(self):
        good=dict(phase='memory_done',soft=self.plan['address_space_bytes'],hard=self.plan['address_space_bytes'],
                  control_mapping_succeeded=True,small_mapping_succeeded=True,result='oversized_mapping_enomem')
        self.assertTrue(resource._classify('memory',self.plan,self.child(good),self.nonce)['enforcement_observed'])
        for changes in (dict(control_mapping_succeeded=False),dict(small_mapping_succeeded=False),
                        dict(hard=0),dict(result='oversized_mapping_succeeded'),dict(result='unknown')):
            result=resource._classify('memory',self.plan,self.child(dict(good,**changes)),self.nonce)
            self.assertEqual(result['status'],'blocked')
        self.assertFalse(resource._classify('memory',self.plan,self.child(good,code=-9),self.nonce)['enforcement_observed'])

    def test_watchdog_and_unsupported_fail_closed_no_fallback(self):
        with patch.object(resource.subprocess,'run',side_effect=subprocess.TimeoutExpired('fixture',1)) as run:
            result=resource._run_one('cpu',self.plan)
            self.assertEqual(result['reason'],'wall_watchdog_elapsed')
            self.assertFalse(result['enforcement_observed'])
            self.assertEqual(run.call_count,1)
            args,kw=run.call_args
            self.assertEqual(args[0][1:5],['-I','-S','-B','-c'])
            self.assertNotIn('preexec_fn',kw)
            self.assertTrue(kw['close_fds'])
            self.assertEqual(kw['env'],{'LANG':'C','LC_ALL':'C'})
            self.assertEqual(kw['timeout'],8)
        with patch.object(resource.sys,'platform','unsupported'),patch.object(resource,'_run_one') as run:
            d=resource.preview()['reviewed_digest']
            result=resource.probe(reviewed_digest=d,allow_probe=True)
            self.assertEqual(result['cpu']['status'],'blocked')
            self.assertEqual(result['address_space']['status'],'blocked')
            run.assert_not_called()

    @unittest.skipUnless(os.name=='posix' and sys.platform.startswith(('linux','darwin')),'POSIX local probe')
    def test_real_fixture_and_cli_observation(self):
        # Actual child launches, one bounded CPU second and two short, untouch-
        # ed anonymous-map controls. The CPU fixture must see the OS's signal
        # here, rather than merely a parsed readback. Mac AS may be blocked.
        expected=resource.preview()
        buf=io.StringIO()
        with redirect_stdout(buf):
            rc=resource.main(['probe','--allow-probe','--reviewed-digest',expected['reviewed_digest']])
        report=json.loads(buf.getvalue())
        self.assertEqual(report['reviewed_digest'],expected['reviewed_digest'])
        for key in ('worker_integration_enforced','physical_ram_enforced','process_tree_enforced','cpu_share_enforced','provider_executed'):
            self.assertIs(report[key],False)
        self.assertTrue(report['cpu']['enforcement_observed'],report)
        memory=report['address_space']
        self.assertIn(memory['status'],('blocked','observed'))
        self.assertEqual(rc,0 if memory['enforcement_observed'] else 1)
        self.assertEqual(memory['test_input']['address_space_bytes'],self.plan['address_space_bytes'])
        print('Actual POSIX probe evidence:',json.dumps(report,sort_keys=True))
