"""Real local deals and payments: no guessed migration or foreign registrations."""
import tempfile
import unittest
from pathlib import Path
from agenthq import core,server,project_history,workbench

class Deals(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.db=core.connect(str(Path(tmp.name)/'fixture.db'));self.addCleanup(self.db.close)
        for name in ('alpha','beta'):
            with self.db:self.db.execute('INSERT INTO projects(slug,name,path) VALUES(?,?,?)',(name,name,'/fixture/'+name))
        self.scope={r['id']:r['scope_token'] for r in self.db.execute('SELECT id,scope_token FROM projects')}
        self.legacy=core.add_deal(self.db,'Legacy',10,currency='EUR')
    def action(self,action,**fields):return server._apply_action(self.db,dict(action=action,**fields))
    def row(self,did):return dict(self.db.execute('SELECT * FROM deals WHERE id=?',(did,)).fetchone())
    def add(self,client,pid,token,**kw):return self.action('deal_add',client=client,project_id=pid,project_token=token,**kw)['id']
    def link(self,did,source,target):
        return self.action('deal_link',id=did,source_project_id=source,source_project_token=self.scope.get(source),
                           project_id=target,project_token=self.scope.get(target))
    def test_create_link_relink_payments_and_legacy(self):
        a=self.add('Alpha',1,self.scope[1],amount=100,currency='USD')
        b=self.add('Beta',2,self.scope[2],amount=20,currency='EUR')
        self.assertIsNone(self.row(self.legacy)['project_id'])
        self.assertEqual(self.row(a)['project_id'],1)
        core.pay(self.db,a,25)
        core.pay(self.db,self.legacy,3)
        self.link(self.legacy,None,1)
        summary=project_history.summary(self.db,1,self.scope[1])['deals']
        self.assertEqual(summary['count'],2)
        self.assertEqual({x['client'] for x in summary['items']},{'Alpha','Legacy'})
        self.assertEqual({x['currency']:x['amount'] for x in summary['payments']},{'USD':25,'EUR':3})
        self.link(a,1,2)
        self.assertEqual(self.row(a)['project_id'],2)
        other=project_history.summary(self.db,2,self.scope[2])['deals']
        self.assertEqual({x['client'] for x in other['items']},{'Alpha','Beta'})
        self.assertEqual(other['payments'],[{'currency':'USD','amount':25}])
        self.link(self.legacy,1,None)
        self.assertIsNone(self.row(self.legacy)['project_id'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM payments').fetchone()[0],2)
    def test_wrong_scope_validation_and_no_silent_legacy_move(self):
        with self.assertRaises(workbench.Conflict):self.add('Denied',1,self.scope[2])
        with self.assertRaises(ValueError):self.add('Denied',None,self.scope[1])
        for kwargs in ({'amount':float('inf')},{'amount':-1},{'currency':'$$$'},{'next_at':'2028-99-01'}):
            with self.assertRaises(ValueError):self.add('Denied',1,self.scope[1],**kwargs)
        self.assertEqual(self.db.execute('SELECT count(*) FROM deals').fetchone()[0],1)
        self.link(self.legacy,None,1)
        with self.assertRaises(workbench.Conflict):self.link(self.legacy,None,2)
        with self.assertRaises(ValueError):self.action('deal_set',id=self.legacy,project_id=2)
        with self.db:self.db.execute("UPDATE projects SET path='/fixture/replacement' WHERE id=2")
        with self.assertRaises(workbench.Conflict):self.link(self.legacy,1,2)
        self.assertEqual(self.row(self.legacy)['project_id'],1)
