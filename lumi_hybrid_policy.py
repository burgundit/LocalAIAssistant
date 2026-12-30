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
