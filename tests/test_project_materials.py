"""Exact registered Git material references, inert previews and no repo writes."""
import unittest

from agenthq import project_materials as materials, server, workspace_records
from test_artifact_workbench import RepoFixture,png_fixture


class ProjectMaterialsTests(RepoFixture):
    def setUp(self):
        super().setUp()
        self.doc=self.write("README.md","# Safe project\nCommitted content.\n")
        self.write("src/demo.py","print('not executed')\n")
        self.write("photo.png",png_fixture())
        self.write(".env.example","excluded")
        (self.repo/"linked.md").symlink_to(self.doc)
        self.sha=self.commit()

    def call(self,action,**fields):
        return server._apply_action(self.conn,{"action":action,"project_id":self.pid,"project_token":self.scope,**fields})

    def target(self,path):
        row=next(f for f in self.call("project_materials_list")["files"] if f["path"]==path)
        return {"commit":self.sha,"path":path,"blob_oid":row["blob_oid"]}

    def test_private_photo(self):
        import base64
        png=base64.b64encode(png_fixture()).decode()
        for bad in ({"png":png},{"png":"AAAA","confirm":True},{"png":png,"confirm":1}):
            with self.assertRaises(ValueError):
                self.call("photo_add",**bad)
        for _ in range(2):
            digest=self.call("photo_add",png=png,confirm=True)["digest"]
        rows=self.call("project_materials_list")["photos"]
        self.assertEqual(len(rows),1)
        self.assertNotIn("png",rows[0])
        self.assertEqual(self.call("photo_view",digest=digest)["png"],png)
        with self.assertRaises(ValueError):
            self.call("photo_view",digest=digest,project_token="invalid")
        with self.assertRaises(ValueError):
            self.call("photo_remove",digest=digest)
        self.call("photo_remove",digest=digest,confirm=True)
        self.assertEqual(self.call("project_materials_list")["photos"],[])

    def test_photo_restore_preserves_scope(self):
        import base64
        from contextlib import closing
        from agenthq import core, selfhost_backup as backup
        png=base64.b64encode(png_fixture()).decode()
        digest=self.call("photo_add",png=png,confirm=True)["digest"]
        backup.create_backup(self.db,self.root/"bundle")
        backup.restore_backup(self.root/"bundle",self.root/"restore")
        with closing(core.connect(str(self.root/"restore"/backup.DATABASE))) as restored:
            request=dict(action="photo_view",project_id=self.pid,project_token=self.scope,digest=digest)
            self.assertEqual(server._apply_action(restored,request)["png"],png)
            request.update(project_id=self.other,project_token=self.other_scope)
            with self.assertRaises(ValueError):
                server._apply_action(restored,request)

    def test_exact_file_previews_and_shared_pins(self):
        listing=self.call("project_materials_list")
        self.assertEqual({x["path"] for x in listing["files"]},{"README.md","src/demo.py","photo.png"})
        self.assertEqual(listing["references"],[])
        self.assertTrue(listing["uploads_supported"])
        target=self.target("README.md");preview=self.call("project_materials_preview",**target)
        self.assertTrue(preview["can_pin"])
        self.assertEqual(preview["preview"]["format"],"markdown-blocks")
        index=(self.repo/".git/index").read_bytes();head=self.git("rev-parse","HEAD")
        result=self.call("project_materials_pin",**target,reviewed_sha256=preview["sha256"],confirm=True)
        self.assertTrue(result["created"])
        self.assertFalse(result["repository_written"])
        duplicate=self.call("project_materials_pin",**target,reviewed_sha256=preview["sha256"],confirm=True)
        self.assertFalse(duplicate["created"])
        self.assertEqual(result["reference"],duplicate["reference"])
        graph=workspace_records.graph(self.conn,self.pid,self.scope)
        self.assertEqual(graph["total_nodes"],1)
        self.assertEqual(graph["nodes"][0]["file"]["blob"],target["blob_oid"])
        self.assertEqual(self.call("project_materials_list")["references"],[result["reference"]])
        self.assertEqual((self.repo/".git/index").read_bytes(),index)
        self.assertEqual(self.git("rev-parse","HEAD"),head)
        generic=self.call("project_materials_preview",**self.target("src/demo.py"))
        self.assertEqual(generic["preview"]["format"],"plain-text")
        self.assertIn("not executed",generic["preview"]["text"])
        image=self.call("project_materials_preview",**self.target("photo.png"))
        self.assertEqual(image["preview"]["format"],"image-metadata")
        self.assertFalse(image["preview"]["raw_image_returned"])
        self.assertFalse(image["can_pin"])

    def test_invalid_scope_path_digest_and_stale_head(self):
        target=self.target("README.md")
        preview=self.call("project_materials_preview",**target)
        for bad in [dict(path="../README.md"),dict(blob_oid="a"*40),dict(path=".env.example"),
                    dict(project_token=self.other_scope),dict(project_id=self.other)]:
            with self.assertRaises(ValueError):self.call("project_materials_preview",**dict(target,**bad))
        with self.assertRaises(ValueError):self.call("project_materials_pin",**target,reviewed_sha256="b"*64,confirm=True)
        with self.assertRaises(ValueError):self.call("project_materials_pin",**target,reviewed_sha256=preview["sha256"],confirm=False)
        self.write("README.md","# Changed\n");self.commit()
        historical=self.call("project_materials_preview",**target)
        self.assertTrue(historical["stale"])
        self.assertFalse(historical["can_pin"])
        with self.assertRaises(ValueError):self.call("project_materials_pin",**target,reviewed_sha256=preview["sha256"],confirm=True)
        self.assertEqual(self.call("project_materials_list")["references"],[])


    def test_sensitive_text_not_returned_and_registration_rebind(self):
        safe=self.target("README.md")
        result=self.call("project_materials_preview",**safe)
        self.call("project_materials_pin",**safe,reviewed_sha256=result["sha256"],confirm=True)
        self.write("settings.txt","password='synthetic-example-not-a-real-secret'\n")
        self.sha=self.commit();target=self.target("settings.txt")
        with self.assertRaises(ValueError):self.call("project_materials_preview",**target)
        # A changed registration nonce cannot inherit prior project references,
        # even if that same commit happens to be available in the rebound repo.
        self.conn.execute("UPDATE projects SET path=? WHERE id=?",("/synthetic/rebind",self.pid))
        self.conn.commit()
        new=self.conn.execute("SELECT scope_token FROM projects WHERE id=?",(self.pid,)).fetchone()[0]
        self.assertNotEqual(new,self.scope)
        self.assertEqual(workspace_records.graph(self.conn,self.pid,new)["nodes"],[])
        with self.assertRaises(ValueError):self.call("project_materials_list")
