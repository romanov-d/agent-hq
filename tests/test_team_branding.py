"""Local team auth, exact revisions and image bytes; no accounts or network."""
import base64
import copy
import concurrent.futures
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import threading
import unittest
import zlib
from agenthq import audit_ledger, core, team_access as t, team_branding as b


def chunk(kind,data):return struct.pack('!I',len(data))+kind+data+struct.pack('!I',zlib.crc32(kind+data)&0xffffffff)


def raster(w=2,h=2,*,extra=b'',payload=None,interlace=0,color=6,depth=8,scan_filter=0):
    header=struct.pack('!IIBBBBB',w,h,depth,color,0,0,interlace)
    if payload is None:payload=zlib.compress(bytes([scan_filter])+b'\xff\x00\x00\xff'*w if h==1 else (bytes([scan_filter])+b'\xff\x00\x00\xff'*w)*h)
    return b.PNG_PREFIX+base64.b64encode(b.PNG_MAGIC+chunk(b'IHDR',header)+extra+chunk(b'IDAT',payload)+chunk(b'IEND',b'')).decode()


def brand(title='Fixture Studio',logo=None,banner=None):return {'schema':b.BRAND_SCHEMA,'title':title,'logo':logo,'banner':banner}


def theme():return {'schema':b.THEME_SCHEMA,'name':'Fixture palette','mode':'dark','palettes':{'light':None,'dark':{'background':'#18191b','sidebar':'#121315','panel':'#202124','surface':'#292b2e','text':'#eeedef','muted':'#a1a1a6','accent':'#a9bcff'}}}


class TeamBrandingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.path=str(Path(tmp.name)/'synthetic.sqlite');self.db=core.connect(self.path);self.addCleanup(self.db.close)
        self.a=t.bootstrap(self.db,'org-a',owner_authorized=True,now=100);self.other=t.bootstrap(self.db,'org-b',owner_authorized=True,now=100)
        invite=t.invite(self.db,self.a['credential'],'org-a','viewer',now=101);self.viewer=t.activate(self.db,'org-a',invite['invitation'],now=102)

    def write(self,rev=0,config=None,look=None,*,credential=None,org='org-a',allow=True,digest=None):
        return b.set_defaults(self.db,credential or self.a['credential'],org,rev,look,config,digest or b.review_digest(org,rev,look,config),allow_update=allow,now=110)

    def read(self,credential=None,org='org-a',now=111):return b.inspect(self.db,credential or self.a['credential'],org,now=now)

    def test_strict_metadata_free_png_and_decoded_bound(self):
        self.assertEqual(b.normalize_brand(brand(logo=raster()))['logo'],raster())
        for invalid in ['https://example.test/a.png','data:image/svg+xml;base64,PHN2Zy8+','data:image/png;base64,AAAA',raster(w=257),raster(interlace=1),raster(color=3),raster(depth=16),raster(scan_filter=5),raster(payload=zlib.compress(b'a'*10000)),raster(payload=zlib.compress(b'123')),raster(payload=zlib.compress(b'\x00'+b'\xff'*8+b'\x00'+b'\xff'*8)+b'junk'),raster(extra=chunk(b'tEXt',b'Secret\x00removed'))]:
            with self.subTest(invalid=invalid[:45]),self.assertRaises(ValueError):b.normalize_brand(brand(logo=invalid))
        corrupted=bytearray(base64.b64decode(raster()[len(b.PNG_PREFIX):]));corrupted[30]^=1
        with self.assertRaises(ValueError):b.normalize_brand(brand(logo=b.PNG_PREFIX+base64.b64encode(corrupted).decode()))
        for title in ('x'*49,'\x00bad','<img>','xx\u202ely'):
            with self.assertRaises(ValueError):b.normalize_brand(brand(title))
        self.assertEqual(b.normalize_brand(brand('  Fixture  '))['title'],'Fixture')

    def test_theme_validation_parity(self):
        self.assertEqual(b.normalize_theme(theme()),theme())
        invalid=theme();invalid['palettes']['dark']['accent']='url(https://example.test)'
        with self.assertRaises(ValueError):b.normalize_theme(invalid)
        invalid=theme();invalid['palettes']['dark']['text']='#202124'
        with self.assertRaises(ValueError):b.normalize_theme(invalid)
        invalid=theme();invalid['extra']='bad'
        with self.assertRaises(ValueError):b.normalize_theme(invalid)

    def test_admin_only_revision_audit_no_cross_org_or_policy(self):
        self.assertEqual(self.read()['revision'],0)
        cfg=brand(logo=raster(),banner=raster(8,2));look=theme()
        for credential in (self.viewer['credential'],self.other['credential'],None):
            with self.assertRaises(ValueError):self.write(config=cfg,look=look,credential=credential,allow=False if credential is None else True)
        with self.assertRaises(ValueError):self.write(config=cfg,look=look,digest='a'*64)
        row=self.write(config=cfg,look=look);self.assertEqual(row['revision'],1);self.assertFalse(row['shared_sync_available']);self.assertFalse(row['policy_changed'])
        self.assertEqual(self.read(self.viewer['credential'])['brand'],cfg)
        self.assertIsNone(self.read(self.other['credential'],'org-b')['brand'])
        with self.assertRaises(t.AccessDenied):self.read(self.a['credential'],'org-b')
        with self.assertRaises(ValueError):self.write(config=brand('Stale'))
        updated=self.write(rev=1,config=brand('Updated'));self.assertEqual(updated['revision'],2)
        reset=self.write(rev=2);self.assertEqual(reset['revision'],3);self.assertIsNone(reset['brand']);self.assertIsNone(reset['theme'])
        page=audit_ledger.export_page(self.db,{'org_id':'org-a','project_id':None,'scope_token':None});events=[e for e in page['events'] if e['event']['action'].startswith('settings.')]
        self.assertEqual([x['event']['target_id'] for x in events],[row['digest'],updated['digest'],reset['digest']]);self.assertEqual(events[-1]['event']['action'],'settings.reset')
        self.assertNotIn(cfg['logo'],json.dumps(events));self.assertNotIn(self.a['credential'],json.dumps(events))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM team_branding_revisions').fetchone()[0],3)

    def test_concurrent_revision_fence_and_role_revocation(self):
        self.write(config=brand('Initial'))
        barrier=threading.Barrier(2)
        def writer(label):
            conn=core.connect(self.path)
            try:
                cfg=brand(label);barrier.wait();return b.set_defaults(conn,self.a['credential'],'org-a',1,None,cfg,b.review_digest('org-a',1,None,cfg),allow_update=True,now=110)['revision']
            except ValueError:return None
            finally:conn.close()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:results=list(pool.map(writer,['First','Second']))
        self.assertEqual(sorted(results,key=lambda v:v or 0),[None,2]);self.assertEqual(self.read()['revision'],2)
        invitation=t.invite(self.db,self.a['credential'],'org-a','admin',now=113);new=t.activate(self.db,'org-a',invitation['invitation'],now=114)
        t.change_org_role(self.db,self.a['credential'],'org-a',new['member_id'],'viewer',now=115)
        with self.assertRaises(ValueError):b.set_defaults(self.db,new['credential'],'org-a',2,None,None,b.review_digest('org-a',2,None,None),allow_update=True,now=116)
        t.revoke_member(self.db,self.a['credential'],'org-a',self.viewer['member_id'],now=117)
        with self.assertRaises(t.AccessDenied):self.read(self.viewer['credential'],now=118)

    def test_tampering_immutable_and_missing_history_detected(self):
        self.write(config=brand('Original'));self.write(rev=1,config=brand('Latest'))
        with self.assertRaises(sqlite3.IntegrityError):self.db.execute('UPDATE team_branding_revisions SET digest=?',('a'*64,))
        self.db.rollback();self.assertEqual(self.read()['brand']['title'],'Latest')
        self.db.execute('DROP TRIGGER team_branding_no_update');self.db.execute('UPDATE team_branding_revisions SET body=? WHERE revision=1',('{}',));self.db.commit()
        with self.assertRaises(ValueError):self.read()
        self.db.execute('DROP TABLE team_branding_revisions');self.db.execute('DELETE FROM meta WHERE key=?',(b.MARKER,));self.db.commit()
        with self.assertRaises(ValueError):self.read()


if __name__=='__main__':unittest.main()
