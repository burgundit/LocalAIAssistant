"""Runtime integration and security regression tests. No live paid calls."""
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from cryptography.exceptions import InvalidTag

import local_assistant as la
import lumi_benchmark as bench
import lumi_cloud as cloud
import lumi_crypto as crypto
import lumi_runtime as runtime
import lumi_worker as worker
from lumi_queue import Storage
from lumi_transport import Client, server


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=Storage(self.root/"queue.sqlite")
        self.key=crypto.new_key()
        env=patch.dict(os.environ,{"LUMI_HOME":str(self.root/"home")})
        env.start();self.addCleanup(env.stop)

    def job(self,value=None):
        jid=str(uuid.uuid4())
        payload=crypto.seal(jid,"job",value or {"kind":"doctor"},self.key)
        self.store.submit(jid,payload)
        return jid,payload

    def test_queue_restart_idempotence_and_ciphertext(self):
        jid,payload=self.job({"kind":"ask","question":"synthetic-private-marker"})
        self.assertNotIn("synthetic-private-marker",payload)
        reopened=Storage(self.store.path)
        self.assertEqual(reopened.submit(jid,payload),"pending")
        with self.assertRaises(ValueError):
            reopened.submit(jid,crypto.seal(jid,"job",{"kind":"doctor"},self.key))
        item=reopened.claim()
        self.assertEqual(item["id"],jid)
        self.assertIsNone(reopened.claim())
        self.assertFalse(reopened.finish(jid,"invalid",result=payload))
        result=crypto.seal(jid,"result",{"ready":True},self.key)
        self.assertTrue(reopened.finish(jid,item["lease"],result=result))
        self.assertEqual(crypto.open_envelope(jid,"result",reopened.status(jid)["result"],self.key),
                         {"ready":True})
        self.assertEqual(reopened.status(jid)["state"],"done")

    def test_envelope_binding_and_tampering(self):
        jid,payload=self.job()
        with self.assertRaises(InvalidTag):
            crypto.open_envelope(str(uuid.uuid4()),"job",payload,self.key)
        with self.assertRaises(InvalidTag):
            crypto.open_envelope(jid,"result",payload,self.key)
        import base64
        raw=bytearray(base64.urlsafe_b64decode(payload));raw[-1]^=1
        with self.assertRaises(InvalidTag):
            crypto.open_envelope(jid,"job",base64.urlsafe_b64encode(raw).decode(),self.key)

    def test_relay_rejects_plaintext_and_reports_heartbeat(self):
        self.assertFalse(self.store.health()["worker_recent"])
        with self.assertRaises(ValueError):
            self.store.submit(str(uuid.uuid4()),"synthetic plaintext")
        self.assertIsNone(self.store.claim())
        self.assertTrue(self.store.health()["worker_recent"])

    def test_worker_rejected_job_is_failed(self):
        jid,_=self.job({"kind":"command","question":"synthetic"})
        self.assertTrue(worker.work_once(self.store,self.key,{},remote=True))
        self.assertEqual(self.store.status(jid)["state"],"failed")

    def test_concurrent_claim_one_worker(self):
        self.job()
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows=list(pool.map(lambda _:self.store.claim(),range(8)))
        self.assertEqual(sum(x is not None for x in rows),1)

    def test_expired_lease_recovered_and_stale_completion_rejected(self):
        jid,payload=self.job()
        a=self.store.claim()
        with self.store.connection() as db:
            db.execute("UPDATE jobs SET lease_until=? WHERE id=?",(time.time()-1,jid))
        b=self.store.claim()
        self.assertEqual(b["attempt"],2)
        self.assertFalse(self.store.finish(jid,a["lease"],result=payload))
        self.assertTrue(self.store.renew(jid,b["lease"]))
        self.assertTrue(self.store.finish(jid,b["lease"],result=payload))

    def test_retry_exhaustion(self):
        jid,payload=self.job()
        for i in range(3):
            a=self.store.claim()
            self.assertEqual(a["attempt"],i+1)
            self.store.finish(jid,a["lease"],retry=True)
            with self.store.connection() as db:
                db.execute("UPDATE jobs SET available=0 WHERE id=?",(jid,))
        self.assertEqual(self.store.status(jid)["state"],"failed")
        self.assertIsNone(self.store.claim())

    def test_budget_atomic_concurrency(self):
        self.store.budget_set("day",100)
        ids=[str(uuid.uuid4()) for _ in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            accepted=list(pool.map(lambda i:self.store.reserve(i,"day",30),ids))
        self.assertEqual(sum(accepted),3)
        self.assertEqual(self.store.budget_status("day")["remaining"],10)
        first=ids[accepted.index(True)]
        self.assertTrue(self.store.settle(first,10))
        self.assertFalse(self.store.settle(first,10))
        self.assertEqual(self.store.budget_status("day")["remaining"],30)

    def test_unknown_paid_outcome_keeps_reservation(self):
        day=cloud.period();self.store.budget_set(day,5000)
        cfg={"cloud":{"enabled":True,"provider":"openai","model":"fixture"}}
        with patch.dict(os.environ,{"OPENAI_API_KEY":"synthetic-key"}):
            with self.assertRaises(RuntimeError):
                cloud.execute(self.store,cfg,"public fixture",urgent=True,approved=True,public_text=True,
                              send=lambda *_:(_ for _ in ()).throw(TimeoutError()))
            self.assertGreater(self.store.budget_status(day)["used_or_reserved"],0)
            with self.assertRaises(ValueError):
                cloud.execute(self.store,cfg,"public fixture",urgent=True,approved=False,public_text=True)
            result=cloud.execute(self.store,cfg,"public fixture",urgent=True,approved=True,public_text=True,
                                 send=lambda *_:("ok",12,4))
        self.assertEqual(result["input_tokens"],12)
        self.assertEqual(self.store.metrics()[0]["input_tokens"],12)

    def test_overspend_is_recorded(self):
        self.store.budget_set("day",10)
        rid=str(uuid.uuid4());self.assertTrue(self.store.reserve(rid,"day",10))
        self.store.settle(rid,20)
        self.assertEqual(self.store.budget_status("day")["used_or_reserved"],20)
        self.assertFalse(self.store.reserve(str(uuid.uuid4()),"day",1))

    def test_remote_transport_is_role_scoped_and_encrypted(self):
        ct,wt="c"*40,"w"*40
        srv=server(self.store,"127.0.0.1",0,ct,wt)
        th=threading.Thread(target=srv.serve_forever,daemon=True);th.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        url=f"http://127.0.0.1:{srv.server_port}"
        client,work=Client(url,ct),Client(url,wt)
        with self.assertRaises(urllib.error.HTTPError) as err: client.claim()
        self.assertEqual(err.exception.code,403)
        with self.assertRaises(urllib.error.HTTPError): work.status(str(uuid.uuid4()))
        payload=crypto.seal(str(uuid.UUID(int=1)),"job",{"kind":"doctor"},self.key)
        jid=str(uuid.UUID(int=1))
        self.assertEqual(client.submit(jid,payload),"pending")
        with patch.object(worker.hybrid,"local_ready",return_value=True):
            self.assertTrue(worker.work_once(work,self.key,{},remote=True))
        result=client.status(jid)
        self.assertEqual(crypto.open_envelope(jid,"result",result["result"],self.key),{"ready":True})
        with self.assertRaises(ValueError): Client("http://192.168.1.2:80",ct)
        with self.assertRaises(ValueError): server(self.store,"0.0.0.0",0,ct,wt)

    def test_remote_pack_requires_configured_alias_and_consent(self):
        source=self.root/"project";source.mkdir()
        (source/"sample.py").write_text("def retry_save(): return 42")
        cfg={"projects":{"public":{"path":str(source)}}}
        job={"kind":"pack","question":"retry_save","project":"public","no_model":True}
        with self.assertRaises(ValueError):
            worker.run_job(job,cfg,remote=True)
        cfg["projects"]["public"]["allow_remote_read"]=True
        out=worker.run_job(job,cfg,remote=True,storage=self.store)
        self.assertIn("retry_save(): return 42",out["content"])
        self.assertFalse((source/".local-ai").exists())
        with self.assertRaises(ValueError):
            worker.run_job({**job,"project":"../secret"},cfg,remote=True)
        with self.assertRaises(ValueError):
            worker.run_job({**job,"cloud_authorized":True},cfg,remote=True)
        with self.assertRaises(ValueError):
            worker.run_job({"kind":"command","question":"anything"},cfg,remote=True)

    def test_submissions_replay_same_envelope(self):
        jid=str(uuid.uuid4())
        r=runtime.submit(self.store,self.key,{"kind":"doctor"},jid)
        self.assertEqual(r["id"],jid)
        self.assertEqual(runtime.submit(self.store,self.key,None,jid)["state"],"pending")
        with self.assertRaises(ValueError):
            runtime.submit(self.store,self.key,{"kind":"ask"},jid)

    def test_cloud_model_rejected_locally(self):
        with patch.object(la,"ollama_tags",return_value={"models":[{"name":"fake","remote_host":"example"}]}):
            self.assertFalse(worker.hybrid.local_ready("fake"))
        self.assertFalse(worker.hybrid.local_ready("fake:cloud"))

    def test_source_cache_key_full_source_changes(self):
        a=la.Candidate(Path("a.py"),"a.py","same",1,"earlier")
        b=la.Candidate(Path("a.py"),"a.py","same",1,"later")
        self.assertNotEqual(la.cache_key("q","m",[a]),la.cache_key("q","m",[b]))

    def test_live_benchmark_parser_with_simulated_usage(self):
        def fake(prompt):
            # Mocked counts are used only to exercise aggregation, never as
            # a real performance result.
            import re
            task=re.search(r"does (\w+) return",prompt).group(1)
            match=re.search(r'def '+task+r'\(\):\n    return "([^"]+)"',prompt)
            return {"prompt_eval_count":len(prompt)//4,"eval_count":4,
                    "response":match.group(1) if match else "missing"}
        result=bench.benchmark("fixture",invoke=fake)
        self.assertEqual(result["baseline_correct"],5)
        self.assertEqual(result["compact_correct"],5)
        self.assertGreater(result["input_reduction_pct"],0)

    def test_wake_is_opt_in_and_local(self):
        with self.assertRaises(ValueError): runtime.wake({},"x")
        cfg={"wake":{"x":{"enabled":True,"mac":"00:11:22:33:44:55","broadcast":"192.168.1.255"}}}
        with patch("socket.socket") as sock:
            result=runtime.wake(cfg,"x")
            self.assertEqual(result["sent"],3)
            packet,addr=sock.return_value.__enter__.return_value.sendto.call_args.args
            self.assertEqual(len(packet),102);self.assertEqual(addr,("192.168.1.255",9))


if __name__=="__main__":
    unittest.main()
