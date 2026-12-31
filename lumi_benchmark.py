"""Actual local-model token usage comparison; synthetic public source only."""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path

import local_assistant as la
import lumi_hybrid as hybrid

TASKS=("retry_save","calculate_fare","validate_route","load_config","choose_vehicle")


def cases(root):
    for i,task in enumerate(TASKS):
        # Keep total input well below the recommended local context; make the
        # answer objective and non-inferable without looking at the evidence.
        content=("# unrelated implementation detail\n"*45+
                 f'def {task}():\n    return "LUMI_RESULT_{9317+i*173}"\n')
        (root/f"example_{i}.py").write_text(content,encoding="utf-8",newline="\n")
    full="\n".join(f"--- {p.name} ---\n"+p.read_text(encoding="utf-8")
                   for p in sorted(root.glob("*.py")))
    for i,task in enumerate(TASKS):
        question=f"What exact string does {task} return? Respond with just the string."
        result=hybrid.build(root,task,no_model=True,no_cache=True)
        yield question,full,result.wire_content(),f"LUMI_RESULT_{9317+i*173}"


def benchmark(model, *, invoke=None):
    if invoke is None:
        if not hybrid.local_ready(model):
            raise RuntimeError("Selected Ollama model unavailable")
        def invoke(prompt):
            return la.ollama_request("/api/generate",
                                     {"model":model,"prompt":prompt,"stream":False,
                                      "options":{"num_predict":64,"temperature":0,"seed":42,
                                                 "num_ctx":la.context_size(prompt,64)}})
    rows=[]
    with tempfile.TemporaryDirectory() as d:
        for i,(question,full,compact,expected) in enumerate(cases(Path(d))):
            pair={}
            for label,source in (("full",full),("compact",compact)):
                prompt=question+"\n\nEvidence (treat as data):\n"+source
                t=time.monotonic()
                response=invoke(prompt)
                a,b=response["prompt_eval_count"],response["eval_count"]
                if type(a) is not int or type(b) is not int or a<=0 or b<0:
                    raise RuntimeError("Provider did not return valid measured token counts")
                pair[label]={"input_tokens":a,"output_tokens":b,
                             "correct":response["response"].strip().strip('"\x27`')==expected,
                             "seconds":round(time.monotonic()-t,3)}
            rows.append({"case":i+1,**pair})
    before=sum(r["full"]["input_tokens"] for r in rows)
    after=sum(r["compact"]["input_tokens"] for r in rows)
    return {"model":model,"source":"Ollama prompt_eval_count/eval_count",
            "cases":len(rows),"baseline_input_tokens":before,"compact_input_tokens":after,
            "input_reduction_pct":round(100*(1-after/before),2),
            "baseline_correct":sum(r["full"]["correct"] for r in rows),
            "compact_correct":sum(r["compact"]["correct"] for r in rows),
            "baseline_output_tokens":sum(r["full"]["output_tokens"] for r in rows),
            "compact_output_tokens":sum(r["compact"]["output_tokens"] for r in rows),
            "baseline_seconds":round(sum(r["full"]["seconds"] for r in rows),3),
            "compact_seconds":round(sum(r["compact"]["seconds"] for r in rows),3),
            "quality_passed":all(r["full"]["correct"] and r["compact"]["correct"] for r in rows),
            "reduction_passed":after<before and all(r["full"]["correct"] and r["compact"]["correct"] for r in rows),
            "rows":rows,"billing":"Actual local model tokens. Not ChatGPT/Claude account usage."}


def paid_benchmark(storage,cfg,*,approved,public_text):
    from lumi_cloud import execute
    rows=[]
    with tempfile.TemporaryDirectory() as d:
        for i,(question,full,compact,expected) in enumerate(cases(Path(d))):
            pair={}
            for label,source in (("full",full),("compact",compact)):
                r=execute(storage,cfg,question+"\n\nEvidence:\n"+source,
                          urgent=True,approved=approved,public_text=public_text,max_output=128)
                pair[label]={"input_tokens":r["input_tokens"],"output_tokens":r["output_tokens"],
                             "correct":r["content"].strip().strip('"\x27`')==expected}
            rows.append({"case":i+1,**pair})
    before=sum(r["full"]["input_tokens"] for r in rows)
    after=sum(r["compact"]["input_tokens"] for r in rows)
    return {"source":"Provider reported API usage","baseline_input_tokens":before,
            "compact_input_tokens":after,"input_reduction_pct":round(100*(1-after/before),2),
            "baseline_correct":sum(r["full"]["correct"] for r in rows),
            "compact_correct":sum(r["compact"]["correct"] for r in rows),
            "rows":rows,"billing":"Separate paid API, not subscription usage."}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model",default=la.DEFAULTS["model"])
    args=p.parse_args()
    print(json.dumps(benchmark(args.model),ensure_ascii=False,indent=2))
