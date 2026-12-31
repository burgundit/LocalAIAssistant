import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import lumi_index as index
import lumi_impact as impact
import lumi_security as security
import lumi_cache as cache
import lumi_usage as usage
import lumi_projects as projects
import lumi_hybrid_policy as routing
import lumi_dashboard as dashboard
from lumi_queue import Storage
import update_lumi_pc as updater
import local_assistant as la


class LocalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"repo"
        self.root.mkdir()
        # The developer's global ignore rules (e.g. dist/) must not change fixtures.
        env=patch.dict(os.environ,{"LUMI_HOME":str(self.root.parent/"home"),
                                   "GIT_CONFIG_COUNT":"1","GIT_CONFIG_KEY_0":"core.excludesFile",
                                   "GIT_CONFIG_VALUE_0":str(self.root.parent/"no-global-ignore")})
        env.start();self.addCleanup(env.stop)

    def write(self,path,text):
        p=self.root/path;p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(text,encoding="utf-8");return p

    def git(self,*args):
        return subprocess.run(["git","-C",str(self.root),*args],check=True,capture_output=True)

    def commit(self):
        self.git("add",".")
        self.git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm","fixture")

    def test_python_ast_syms_incremental_and_removed(self):
        p=self.write("core.py","def calculate():\n    return 42\n")
        self.write("caller.py","from core import calculate\n")
        a=index.lookup(self.root,"calculate")
        self.assertEqual(a["hits"][0]["file"],"core.py")
        self.assertEqual(a["hits"][0]["line"],1)
        b=index.lookup(self.root,"calculate")
        self.assertEqual(b["cache_hits"],2)
        p.write_text("def recalculate():\n    return 43\n")
        c=index.lookup(self.root,"calculate")
        self.assertEqual(c["hits"],[])
        self.assertEqual(c["cache_misses"],1)
        p.unlink()
        self.assertEqual(index.lookup(self.root,"recalculate")["hits"],[])

    def test_js_symbols_dependencies(self):
        self.write("app.mjs","import {x} from './helper.mjs';\nexport function compute(){return x;}")
        self.write("helper.mjs","export const x=1;")
        a=index.lookup(self.root,"compute")
        self.assertEqual(a["hits"][0]["local_dependencies"],["helper.mjs"])

    def test_secret_metadata_not_indexed(self):
        self.write("data.py","def sensitive():pass\nvalue='"+("ghp_"+"x"*40)+"'")
        self.assertFalse(index.lookup(self.root,"sensitive")["hits"])

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_impact_select_and_release(self):
        self.git("init","-q")
        self.write("dist/a.mjs","export const a=1;")
        self.write("dist/b.mjs","export const b=1;")
        self.write("a.test.mjs","import test from 'node:test';\nimport {a} from './dist/a.mjs';\ntest('a',()=>{});")
        self.write("b.test.mjs","import test from 'node:test';\nimport {b} from './dist/b.mjs';\ntest('b',()=>{});")
        self.commit()
        self.write("dist/a.mjs","export const a=2;")
        entry={"profile":"web-game","node_tests":["a.test.mjs","b.test.mjs"]}
        p=impact.plan(self.root,entry,"HEAD")
        self.assertEqual(p["mode"],"selected",p)
        self.assertEqual(p["tests"],["a.test.mjs"])
        self.assertEqual(impact.plan(self.root,entry,"HEAD",release=True)["mode"],"full")
        self.write("dist/a.mjs","export const a=2;\nimport(variable)")
        self.assertEqual(impact.plan(self.root,entry,"HEAD")["mode"],"full")

    @unittest.skipUnless(shutil.which("git") and shutil.which("node"),"git/node required")
    def test_actual_selected_node_run_and_approval(self):
        self.git("init","-q")
        self.write("a.mjs","export const a=1;")
        self.write("b.mjs","export const b=2;")
        self.write("a.test.mjs","import {a} from './a.mjs';\nimport test from 'node:test';\ntest('a',()=>{});")
        self.write("b.test.mjs","import {b} from './b.mjs';\nimport test from 'node:test';\ntest('b',()=>{});")
        self.commit();self.write("a.mjs","export const a=3;")
        entry={"profile":"web-game","node_tests":["a.test.mjs","b.test.mjs"]}
        with self.assertRaises(ValueError):
            projects.project_test(self.root,entry,approved=False,base="HEAD")
        result=projects.project_test(self.root,entry,approved=True,base="HEAD")
        self.assertTrue(result["passed"])
        self.assertEqual(result["mode"],"selected")
        self.assertEqual(result["test_count"],1)

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_doc_only_and_uncovered_changes(self):
        self.git("init","-q");self.write("README.md","one");self.commit()
        self.write("README.md","two")
        entry={"profile":"canon"}
        self.assertEqual(impact.plan(self.root,entry,"HEAD")["mode"],"skip")
        self.assertEqual(impact.plan(self.root,entry,"HEAD",release=True)["mode"],"full")
        self.write("config.json","{}")
        self.assertEqual(impact.plan(self.root,entry,"HEAD")["mode"],"full")

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_summary_cache_shared_worktree_and_content_changes(self):
        self.git("init","-q")
        self.write("core.py","def calculate(): return 42")
        self.commit()
        sibling=self.root.parent/"sibling"
        self.git("worktree","add","-qb","fixture",str(sibling))
        def pack(root):
            return la.generate_pack(root,"calculate","mock",".local-ai/pack.md",5,10000,5000,100000,False,False)
        with patch("local_assistant.model_pack",return_value="answer") as model:
            a=pack(self.root);b=pack(sibling)
            self.assertFalse(a.cache_hit)
            self.assertTrue(b.cache_hit)
            self.assertEqual(model.call_count,1)
            (sibling/"core.py").write_text("def calculate(): return 43")
            self.assertFalse(pack(sibling).cache_hit)
            self.assertEqual(model.call_count,2)

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_private_lumi_home_not_inside_repo(self):
        from lumi_queue import home
        self.git("init","-q")
        with patch.dict(os.environ,{"LUMI_HOME":str(self.root/"local-private")}):
            with self.assertRaises(ValueError):home()

    def test_cache_ttl(self):
        c=cache.SummaryCache(self.root)
        with patch("lumi_cache.time.time",return_value=100):c.put("a","value")
        with patch("lumi_cache.time.time",return_value=100+cache.TTL+1):
            self.assertIsNone(c.get("a"))

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_built_in_security_no_secret_output(self):
        self.git("init","-q");self.write("README.md","ok");self.commit()
        self.write("src.py","value='"+("ghp_"+"x"*40)+"'")
        self.write("credentials.json",'{"example":"synthetic"}')
        with patch("lumi_security.shutil.which",return_value=None):
            r=security.scan(self.root)
        self.assertEqual(r["status"],"findings")
        self.assertEqual(r["builtin_flagged_files"],2)
        self.assertNotIn("ghp_"+"x"*40,json.dumps(r))

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_gitleaks_absence_not_pass(self):
        self.git("init","-q");self.write("README.md","ok");self.commit()
        self.write("app.py","value=1")
        with patch("lumi_security.shutil.which",return_value=None):
            r=security.scan(self.root,require_gitleaks=True)
        self.assertEqual(r["status"],"incomplete")
        self.assertFalse(r["complete"])

    @unittest.skipUnless(shutil.which("git"),"git unavailable")
    def test_gitleaks_exit_contract_and_no_raw_output(self):
        self.git("init","-q");self.write("README.md","ok");self.commit()
        self.write("a.py","value=1")
        original=subprocess.run
        def mock(cmd,*args,**kwargs):
            if "stdin" in cmd:
                self.assertIn("--redact=100",cmd)
                self.assertIn("--exit-code",cmd)
                return subprocess.CompletedProcess(cmd,17,stdout=b"dummy private scanner output")
            return original(cmd,*args,**kwargs)
        with patch("lumi_security.shutil.which",return_value="/usr/bin/gitleaks"),patch("lumi_security.subprocess.run",side_effect=mock):
            r=security.scan(self.root)
        self.assertTrue(r["external_findings"])
        self.assertEqual(r["status"],"findings")
        self.assertNotIn("dummy private",json.dumps(r))

    def log(self,name,rows):
        return self.write(name,"\n".join(json.dumps(r) for r in rows)+"\n")

    def claude_row(self,request,input_,read=10,write=5):
        return {"type":"assistant","requestId":request,"message":{"id":"unused","content":"private text",
            "usage":{"input_tokens":input_,"cache_read_input_tokens":read,"cache_creation_input_tokens":write,"output_tokens":7}}}

    def test_claude_dedupe_and_comparison(self):
        a=self.log("before.jsonl",[self.claude_row("r1",100),self.claude_row("r1",100)])
        b=self.log("after.jsonl",[self.claude_row("r2",50)])
        r=usage.compare("claude",[a],[b],same_task=True,baseline_seconds=10,optimized_seconds=8)
        self.assertTrue(r["comparison_valid"])
        self.assertEqual(r["baseline"]["input_tokens"],115)
        self.assertEqual(r["optimized"]["input_tokens"],65)
        self.assertEqual(r["duration"]["reduction_pct"],20)
        self.assertNotIn("private text",json.dumps(r))
        self.assertNotIn("r1",json.dumps(r))

    def test_usage_comparison_requires_attestation(self):
        a=self.log("a.jsonl",[self.claude_row("a",100)])
        b=self.log("b.jsonl",[self.claude_row("b",70)])
        r=usage.compare("claude",[a],[b])
        self.assertIsNone(r["input_reduction_pct"])

    def test_usage_overlap_rejected(self):
        a=self.log("first.jsonl",[self.claude_row("same",100)])
        b=self.log("second.jsonl",[self.claude_row("same",100)])
        with self.assertRaises(ValueError):
            usage.compare("claude",[a],[b],same_task=True)

    def test_codex_cumulative_not_summed(self):
        def event(n):
            return {"type":"event_msg","payload":{"type":"token_count","info":{"total_token_usage":{
                "input_tokens":n,"cached_input_tokens":n//2,"output_tokens":n//10}}}}
        p=self.log("rollout.jsonl",[{"type":"session_meta","payload":{"id":"hidden-id"}},event(100),event(150),event(150)])
        r=usage.collect("codex",[p])
        self.assertTrue(r["complete"])
        self.assertEqual(r["input_tokens"],150)
        self.assertEqual(r["cached_input_tokens"],75)
        self.assertEqual(r["records"],1)
        self.assertNotIn("hidden-id",json.dumps(r))

    def test_dashboard_aggregate_numeric(self):
        s=Storage(self.root/"runtime.sqlite")
        s.record_operation("test","passed",2.5,1)
        s.record_operation("security","partial",1,2)
        report={"agent":"claude","baseline":{"input_tokens":100,"cached_input_tokens":10},
                "optimized":{"input_tokens":50,"cached_input_tokens":5},"comparison_valid":True,
                "same_task_attested":True,"input_reduction_pct":50}
        path=Path(os.environ["LUMI_HOME"])/"usage-comparison-claude.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(report))
        html=dashboard.write_dashboard(s).read_text(encoding="utf-8")
        self.assertIn("50.0%",html)
        self.assertIn("Development checks",html)
        self.assertNotIn(str(self.root),html)

    def test_route_deterministic_and_budget(self):
        self.assertEqual(routing.task_route("symbols",local_ready=False)["route"],"deterministic")
        self.assertEqual(routing.task_route("context",local_ready=False)["route"],"deterministic")
        self.assertEqual(routing.task_route("architecture",local_ready=True)["route"],"queue")
        self.assertEqual(routing.task_route("architecture",local_ready=False,urgent=True,cloud_authorized=True,
                                           estimated_tokens=50,remaining_tokens=50)["route"],"cloud")
        self.assertFalse(routing.task_route("draft",local_ready=True)["cloud_executed"])

    def test_updater_pins_remote_and_no_force(self):
        sha="a"*40
        with patch("update_lumi_pc.git",side_effect=["https://github.com/burgundit/LocalAIAssistant.git",
                      "main","","",sha,"",sha]) as mock:
            self.assertTrue(updater.verify_checkout(self.root,sha,update=True)["verified"])
        args=[c.args for c in mock.call_args_list]
        self.assertTrue(any("--ff-only" in a for a in args))
        self.assertFalse(any("--force" in a for a in args))
        with patch("update_lumi_pc.git",side_effect=["https://github.com/burgundit/LocalAIAssistant.git","main","","","b"*40]) as mock:
            with self.assertRaises(ValueError): updater.verify_checkout(self.root,sha,update=True)
            self.assertFalse(any("merge" in c.args for c in mock.call_args_list))

    def test_updater_wrong_origin_dirty(self):
        sha="a"*40
        with patch("update_lumi_pc.git",return_value="https://example.invalid/other.git"):
            with self.assertRaises(ValueError):updater.verify_checkout(self.root,sha)
        with patch("update_lumi_pc.git",side_effect=["https://github.com/burgundit/LocalAIAssistant.git","main"," M local.py"]):
            with self.assertRaises(ValueError):updater.verify_checkout(self.root,sha)


if __name__=="__main__":
    unittest.main()
