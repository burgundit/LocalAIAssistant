"""Pure routing policy; no network calls or automatic paid execution."""
from dataclasses import dataclass
from enum import Enum

class Route(str, Enum):
    LOCAL = "local"
    CLOUD = "cloud"
    QUEUE = "queue"

@dataclass(frozen=True)
class Job:
    requires_cloud: bool = False
    urgent: bool = False
    estimated_tokens: int = 0

def route(job: Job, *, local_ready: bool, cloud_authorized: bool = False,
          remaining_tokens: int = 0) -> Route:
    """Fail closed. Cloud authorization and budget are both mandatory."""
    if job.estimated_tokens < 0 or remaining_tokens < 0:
        raise ValueError("Token counts must be nonnegative")
    if local_ready and not job.requires_cloud:
        return Route.LOCAL
    if (job.urgent and cloud_authorized and job.estimated_tokens > 0
            and job.estimated_tokens <= remaining_tokens):
        return Route.CLOUD
    return Route.QUEUE


def task_route(kind: str, *, local_ready: bool, urgent=False, cloud_authorized=False,
               estimated_tokens=0, remaining_tokens=0):
    """Advisory typed routing. Deterministic work never needs model execution."""
    if type(estimated_tokens) is not int or type(remaining_tokens) is not int or min(estimated_tokens,remaining_tokens)<0:
        raise ValueError("Invalid token budget")
    if kind in {"locate","symbols","test_plan","security_scan","dashboard","usage"}:
        return {"route":"deterministic","tool":{
            "locate":"local_ai_find","symbols":"local_ai_symbols","test_plan":"local_ai_test_plan",
            "security_scan":"lumi_security.py","dashboard":"lumi_runtime.py dashboard",
            "usage":"lumi_usage.py"}[kind],"cloud_executed":False}
    if kind == "context":
        return {"route":"local_model" if local_ready else "deterministic",
                "tool":"local_ai_pack","cloud_executed":False}
    if kind not in {"draft","architecture","complex_review"}:
        raise ValueError("Unsupported task kind")
    decision=route(Job(kind!="draft",urgent,estimated_tokens),local_ready=local_ready,
                   cloud_authorized=cloud_authorized,remaining_tokens=remaining_tokens)
    return {"route":decision.value,"tool":"local_ai_ask" if decision is Route.LOCAL else None,
            "cloud_executed":False,"note":"Advisory only; no paid request or reservation"}
