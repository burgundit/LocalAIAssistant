"""Local-first routing shared by Lumi CLI and MCP. Never calls a cloud API."""
from __future__ import annotations

import argparse
import json
import urllib.error
from dataclasses import dataclass
from pathlib import Path

import local_assistant as la
from lumi_hybrid_policy import Job, Route, route


def local_ready(model: str) -> bool:
    """Check the selected model, not just whether the PC answers."""
    try:
        if not isinstance(model,str) or "cloud" in model.lower():
            return False
        return any(isinstance(item, dict) and item.get("name") == model
                   and not item.get("remote_host") and not item.get("remote_model")
                   for item in la.ollama_tags(timeout=3).get("models", []))
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def plan(model: str, *, requires_cloud: bool = False, urgent: bool = False,
         estimated_tokens: int = 0, cloud_authorized: bool = False,
         remaining_tokens: int = 0) -> dict:
    """Advisory only. The agent must obtain actual authorization independently."""
    ready = local_ready(model)
    decision = route(Job(requires_cloud, urgent, estimated_tokens),
                     local_ready=ready, cloud_authorized=cloud_authorized,
                     remaining_tokens=remaining_tokens)
    return {"route": decision.value, "local_ready": ready,
            "estimated_tokens": estimated_tokens,
            "cloud_executed": False, "queued": False,
            "note": "Recommendation only. No paid request or job submission."}


@dataclass(frozen=True)
class HybridPack:
    pack: la.Pack
    mode: str
    index_hits: int = 0
    index_misses: int = 0
    profile_name: str = "default"

    def wire_content(self) -> str:
        """Send the evidence once. Keep the full metrics and paths in the local file."""
        body, marker, _ = self.pack.content.rpartition("\n\n---\n## Evidence index\n")
        if not marker:
            body = self.pack.content
        elif self.pack.used_model:
            body += "\n\nEvidence files: " + ", ".join(
                item.relative for item in self.pack.selected)
        return f"<!-- Lumi mode: {self.mode}; no cloud request -->\n" + body

    def metrics(self) -> dict:
        # Count the actual returned document, including the metadata.
        delivered = la.estimate_tokens(self.wire_content())
        legacy = la.estimate_tokens(self.pack.content)
        baseline = self.pack.scanned_tokens
        return {"mode": self.mode, "profile": self.profile_name, "scanned_files": self.pack.scanned_files,
                "scanned_estimated_tokens": baseline,
                "selected_estimated_tokens": self.pack.input_tokens,
                "delivered_estimated_tokens": delivered,
                "legacy_pack_estimated_tokens": legacy,
                "legacy_to_delivered_reduction_pct": round(100 * (1 - delivered / legacy), 2),
                "scanned_to_delivered_reduction_pct":
                    round(100 * (1 - delivered / baseline), 2) if baseline else None,
                "cache_hit": self.pack.cache_hit, "index_hits": self.index_hits,
                "index_misses": self.index_misses, "cloud_executed": False,
                "measurement": "Estimated text tokens, not account usage."}


def build(root: Path, question: str, *, model: str | None = None,
          max_files: int | None = None, max_chars: int | None = None,
          no_model: bool = False, no_cache: bool = False,
          output: Path | None = None, worker: bool = False,
          profile_name: str = "auto", base: str | None = None,
          incremental: bool = False) -> HybridPack:
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Project directory does not exist.")
    cfg = {} if worker else la.load_config(root)
    if worker and output is None:
        raise ValueError("Worker requires an explicitly configured private output path")
    # Only the internal worker may choose a private destination outside .local-ai.
    output_dir = output.parent if worker else None
    destination = str(output or cfg.get("output", la.DEFAULTS["output"]))
    la.resolve_output(root, destination, output_dir=output_dir)
    import lumi_projects as projects
    from lumi_scope import scan_scope
    only_paths = projects.changed_paths(root, base) if base is not None else None
    profile_name, profile, exclusions, only_paths = scan_scope(
        root, profile_name, configured=cfg.get("profile"),
        base_dirs=la.IGNORED_DIRS, only_paths=only_paths,
    )
    if max_files is None and profile_name != "default" and "max_files" not in cfg:
        max_files = profile["max_files"]
    def setting(name, override=None):
        return cfg.get(name, la.DEFAULTS[name]) if override is None else override
    selected_model = model or setting("model")
    limits = [int(setting("max_files", max_files)), int(setting("max_chars", max_chars)),
              int(setting("max_chars_per_file")), int(setting("max_file_bytes"))]
    if min(limits) <= 0:
        raise ValueError("File and character limits must be positive.")

    # Preserve the existing local cache and evidence selection. An unavailable
    # local model is not permission to make a remote call.
    available = not no_model and local_ready(selected_model)
    decision = route(Job(), local_ready=available)
    use_model = decision is Route.LOCAL
    mode = "local_model" if use_model else ("extract_requested" if no_model else "extract_offline")
    index = projects.ScoreCache(root) if incremental and not no_cache else None
    def generate(extract):
        return la.generate_pack(root, question, selected_model, destination,
                                *limits, no_model=extract, no_cache=no_cache,
                                only_paths=only_paths, ignored_dirs=exclusions, score_cache=index,
                                output_dir=output_dir)
    try:
        try:
            pack = generate(not use_model)
        except (OSError, KeyError, ValueError, urllib.error.URLError):
            if not use_model:
                raise
            pack = generate(True)
            mode = "extract_after_local_error"
        return HybridPack(pack, mode, index.hits if index else 0, index.misses if index else 0, profile_name)
    finally:
        if index:
            index.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pack")
    p.add_argument("--path", default=".", type=Path)
    p.add_argument("--question", required=True)
    p.add_argument("--model")
    p.add_argument("--no-model", action="store_true")
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--max-files", type=int)
    p.add_argument("--max-chars", type=int)
    p.add_argument("--profile", default="auto", choices=["auto", "default", "web-game", "unity", "canon"])
    p.add_argument("--base")
    p.add_argument("--incremental",action="store_true")
    r = sub.add_parser("plan")
    r.add_argument("--model", default=la.DEFAULTS["model"])
    r.add_argument("--requires-cloud", action="store_true")
    r.add_argument("--urgent", action="store_true")
    r.add_argument("--cloud-authorized", action="store_true",
                   help="Advisory simulation only; sends nothing")
    r.add_argument("--estimated-tokens", type=int, default=0)
    r.add_argument("--remaining-tokens", type=int, default=0)
    a = parser.parse_args()
    try:
        if a.command == "plan":
            value = plan(a.model, requires_cloud=a.requires_cloud, urgent=a.urgent,
                         cloud_authorized=a.cloud_authorized,
                         estimated_tokens=a.estimated_tokens, remaining_tokens=a.remaining_tokens)
        else:
            result = build(a.path, a.question, model=a.model, max_files=a.max_files,
                           max_chars=a.max_chars, no_model=a.no_model, no_cache=a.no_cache,
                           profile_name=a.profile, base=a.base, incremental=a.incremental)
            value = result.metrics()
            value["output"] = str(result.pack.output_path)
        print(json.dumps(value, ensure_ascii=False, indent=2))
    except (LookupError, OSError, ValueError, TypeError) as error:
        parser.exit(2, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
