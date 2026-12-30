"""Opt-in, standalone public-text cloud requests with a persistent token ledger.

No worker or MCP tool invokes this module. This is separate API billing, not
Claude/Codex subscription usage. Unknown outcomes keep the reservation held.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import urllib.request
import uuid

from lumi_hybrid_policy import Job, Route, route
from lumi_transport import NoRedirect

PROVIDERS={"openai":"https://api.openai.com/v1/responses",
           "anthropic":"https://api.anthropic.com/v1/messages"}


def period():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def allowance(prompt,max_output):
    # UTF-8 bytes are conservative for ordinary text tokenizers; reserve
    # additional protocol headroom. Actual billing is still provider reported.
    if not isinstance(prompt,str) or not 0<len(prompt)<=12_000:
        raise ValueError("Public prompt length must be 1..12000 characters")
    if type(max_output) is not int or not 1<=max_output<=4096:
        raise ValueError("Output token limit must be 1..4096")
    return len(prompt.encode("utf-8"))+1024+max_output


def credentials(provider):
    name={"openai":"OPENAI_API_KEY","anthropic":"ANTHROPIC_API_KEY"}.get(provider)
    if not name or not os.environ.get(name):
        raise ValueError("Provider credential missing")
    return os.environ[name]


def api_call(provider,model,prompt,max_output,credential):
    if provider=="openai":
        request_body={"model":model,"input":prompt,"max_output_tokens":max_output,"store":False}
        headers={"Authorization":"Bearer "+credential}
    elif provider=="anthropic":
        request_body={"model":model,"messages":[{"role":"user","content":prompt}],"max_tokens":max_output}
        headers={"x-api-key":credential,"anthropic-version":"2023-06-01"}
    else:
        raise ValueError("Unsupported provider")
    req=urllib.request.Request(PROVIDERS[provider],data=json.dumps(request_body).encode(),
                               headers={**headers,"Content-Type":"application/json"},method="POST")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(req,timeout=120) as response:
        raw=response.read(2_000_001)
    if len(raw)>2_000_000:
        raise ValueError("Response too large")
    obj=json.loads(raw)
    usage=obj["usage"]
    if provider=="openai":
        content="\n".join(x["text"] for item in obj.get("output",[]) if item.get("type")=="message"
                          for x in item.get("content",[]) if x.get("type")=="output_text")
        a,b=usage["input_tokens"],usage["output_tokens"]
    else:
        content="\n".join(x["text"] for x in obj.get("content",[]) if x.get("type")=="text")
        a,b=usage["input_tokens"],usage["output_tokens"]
        a+=usage.get("cache_creation_input_tokens",0)+usage.get("cache_read_input_tokens",0)
    if any(type(v) is not int or v<0 for v in (a,b)):
        raise ValueError("Invalid usage from provider")
    return content,a,b


def execute(storage,cfg,prompt,*,urgent,approved,public_text,max_output=512,send=api_call):
    cloud=cfg.get("cloud",{})
    if (cloud.get("enabled") is not True or urgent is not True or approved is not True
            or public_text is not True):
        raise ValueError("Cloud requires enabled configuration, urgency, explicit approval and public text")
    provider,model=cloud.get("provider"),cloud.get("model")
    if provider not in PROVIDERS or not isinstance(model,str) or not model:
        raise ValueError("Configure an explicit provider/model")
    reserved=allowance(prompt,max_output)
    day=period()
    decision=route(Job(requires_cloud=True,urgent=True,estimated_tokens=reserved),
                   local_ready=False,cloud_authorized=True,
                   remaining_tokens=storage.budget_status(day)["remaining"])
    if decision is not Route.CLOUD:
        raise ValueError("Insufficient token budget")
    credential=credentials(provider)
    rid=str(uuid.uuid4())
    if not storage.reserve(rid,day,reserved):
        raise ValueError("Insufficient token budget or concurrent reservation")
    try:
        content,a,b=send(provider,model,prompt,max_output,credential)
        if any(type(v) is not int or v<0 for v in (a,b)):
            raise ValueError("Invalid usage")
    except Exception:
        # Ambiguous timeout: do not retry or release a possibly charged call.
        raise RuntimeError("Provider outcome unknown; reservation retained: "+rid) from None
    if not storage.settle(rid,a+b):
        raise RuntimeError("Ledger reconciliation required: "+rid)
    storage.record("cloud",input_tokens=a,output_tokens=b)
    return {"reservation":rid,"input_tokens":a,"output_tokens":b,"content":content,
            "budget":storage.budget_status(day)}
