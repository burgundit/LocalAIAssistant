import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import lumi_hybrid as hybrid
import lumi_projects as projects
from lumi_queue import Storage
from lumi_dashboard import write_dashboard


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"repo";self.root.mkdir()
        env=patch.dict(os.environ,{"LUMI_HOME":str(self.root.parent/"home")})
        env.start();self.addCleanup(env.stop)

    def git(self,*args):
        return subprocess.run(["git","-C",str(self.root),*args],check=True,capture_output=True)

    def test_profile_and_incremental_cache(self):
        (self.root/"dist").mkdir()
        file=self.root/"dist"/"routes.mjs"
        file.write_text("export function retry_save(){return 42;}")
        for n in range(2):
            result=hybrid.build(self.root,"retry_save",profile_name="web-game",incremental=True,no_model=True)
            self.assertIn("return 42",result.wire_content())
            self.assertEqual(result.index_hits,n)
        file.write_text("export function retry_save(){return 43;}")
        result=hybrid.build(self.root,"retry_save",profile_name="web-game",incremental=True,no_model=True)
        self.assertIn("return 43",result.wire_content())
        self.assertEqual(result.index_misses,1)

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_git_diff_includes_only_changes(self):
        self.git("init","-q")
        (self.root/"one.py").write_text("def marker(): return 1")
        (self.root/"two.py").write_text("def marker(): return 2")
        self.git("add",".")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","initial")
        (self.root/"two.py").write_text("def marker(): return 3")
        result=hybrid.build(self.root,"marker",base="HEAD",no_model=True)
        self.assertIn("return 3",result.wire_content())
        self.assertNotIn("return 1",result.wire_content())
        self.assertEqual(result.pack.scanned_files,1)

    @unittest.skipUnless(shutil.which("node"),"node unavailable")
    def test_web_game_adapter(self):
        (self.root/"game.test.mjs").write_text("import test from 'node:test'; test('fixture',()=>{});")
        entry={"profile":"web-game","node_tests":["game.test.mjs"]}
        self.assertTrue(projects.project_test(self.root,entry,approved=True)["passed"])
        with self.assertRaises(ValueError): projects.project_test(self.root,entry,approved=False)

    def test_canon_adapter(self):
        (self.root/"validator.py").write_text("raise SystemExit(0)")
        entry={"profile":"canon","validator":"validator.py"}
        self.assertTrue(projects.project_test(self.root,entry,approved=True)["passed"])
        (self.root/"validator.py").write_text("raise SystemExit(1)")
        self.assertFalse(projects.project_test(self.root,entry,approved=True)["passed"])
        with self.assertRaises((OSError,ValueError)):
            projects.project_test(self.root,{"profile":"canon","validator":"../outside.py"},approved=True)

    def test_read_only_handoff(self):
        repo="fixture/private"
        entry={"github":repo,"handoff_issue":2,"handoff_id":123}
        bodies=[{"private":True,"full_name":repo},{"id":123,"number":2,"state":"open",
                "title":"[AI 인수인계] Claude · Codex 작업 현황","body":"<!-- handoff-v1:start -->\nfixture\n<!-- handoff-v1:end -->"},
                {"sha":"a"*40}]
        with patch("lumi_projects.subprocess.run",side_effect=[
                subprocess.CompletedProcess([],0,stdout=json.dumps(x)) for x in bodies]) as mock:
            r=projects.read_handoff(entry)
        self.assertEqual(r["main_head"],"a"*40)
        self.assertIn("fixture",r["body"])
        self.assertTrue(all("GET" in call.args[0] for call in mock.call_args_list))
        bodies[0]["private"]=False
        with patch("lumi_projects.subprocess.run",side_effect=[
                subprocess.CompletedProcess([],0,stdout=json.dumps(x)) for x in bodies]):
            with self.assertRaises(ValueError): projects.read_handoff(entry)

    def test_dashboard(self):
        store=Storage(self.root.parent/"metrics.sqlite")
        store.record("extract_offline",1000,200)
        p=write_dashboard(store)
        text=p.read_text(encoding="utf-8")
        self.assertIn("80.0%",text)
        self.assertNotIn(str(self.root),text)

    def test_cli_subprocess_local_queue(self):
        tool=Path(__file__).with_name("lumi_runtime.py")
        def run(*args):
            return json.loads(subprocess.run([sys.executable,str(tool),*args],check=True,capture_output=True,
                                             text=True,encoding="utf8").stdout)
        run("init")
        jid=run("submit","--kind","doctor")["id"]
        self.assertEqual(run("status",jid)["state"],"pending")
        self.assertTrue(run("worker","--once")["worked"])
        self.assertEqual(run("status",jid)["state"],"done")
        self.assertTrue(run("health")["worker_recent"])


if __name__=="__main__":
    unittest.main()
