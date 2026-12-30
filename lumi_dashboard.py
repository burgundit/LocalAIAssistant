"""Local-only developer operations and usage report, with no source or identifiers."""
from __future__ import annotations

import html
import json
import math
from lumi_queue import home
from lumi_cloud import period
from local_assistant import atomic_write_text


def esc(value):
    return html.escape(str(value))


def number(value):
    return f"{value:,}" if type(value) is int else (f"{value:.2f}" if type(value) is float and math.isfinite(value) else "—")


def pct(value):
    return f"{value:.1f}%" if type(value) in {int,float} and math.isfinite(value) else "—"


def numeric_report(name):
    path=home()/name
    if not path.is_file() or path.stat().st_size>128*1024:
        return {}
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):
        return {}


def table(headers, rows):
    return '<div class="scroll"><table><thead><tr>'+''.join(f"<th>{esc(h)}</th>" for h in headers)+"</tr></thead><tbody>"+''.join(
        "<tr>"+''.join(f"<td>{esc(v)}</td>" for v in row)+"</tr>" for row in rows
    )+"</tbody></table></div>"


def write_dashboard(store):
    usage=store.metrics()
    budget=store.budget_status(period())
    health=store.health()
    page="""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lumi development operations</title><style>
:root{color-scheme:light dark;--panel:light-dark(#fff,#1c2430);--border:light-dark(#dde4ec,#344150)}
body{max-width:1150px;margin:0 auto;padding:32px 20px;font:15px/1.5 system-ui;background:light-dark(#f1f5f8,#101721);color:light-dark(#172f43,#edf5fb)}
h1{font-size:30px;margin:0}h2{font-size:19px;margin:24px 0 10px}p{margin:6px 0 15px;color:light-dark(#526476,#b1bfce)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}.card,section{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:16px}
.card strong{display:block;font-size:25px}.card small{font-size:13px}section{margin-top:16px}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}
th,td{text-align:right;padding:9px;border-bottom:1px solid var(--border)}th:first-child,td:first-child{text-align:left}
</style></head><body><h1>Lumi development operations</h1><p>Local report. No prompts, source, project paths, session identifiers or API credentials.</p>"""
    page+='<div class="cards">'
    for label,value,note in [
        ("Worker","Recent" if health["worker_recent"] else "Not confirmed","Local heartbeat only"),
        ("Paid token cap",number(budget["cap"]),"UTC daily cap"),
        ("Reserved / used",number(budget["used_or_reserved"]),"Explicit paid API only"),
        ("Remaining",number(budget["remaining"]),"Not subscription allowance"),
    ]:
        page+=f'<div class="card"><small>{esc(label)}</small><strong>{esc(value)}</strong><p>{esc(note)}</p></div>'
    page+='</div>'
    page+='<section><h2>Context pack estimates and reported model counters</h2><p>Pack reductions compare estimated strings; live Ollama and cloud rows are reported counters, not account consumption. Their baselines differ.</p>'
    rows=[]
    for row in usage:
        baseline,delivered=row["baseline"],row["delivered"]
        reduction=pct(100*(1-delivered/baseline)) if baseline and delivered is not None else "—"
        row_values=[row["mode"],number(row["runs"]),number(baseline),number(delivered),
                    number(row["input_tokens"]),number(row["output_tokens"]),number(row["cache_hits"]),reduction]
        rows.append(row_values)
    page+=table(["Mode","Runs","Baseline","Delivered","Input","Output","Cache hits","Reduction"],rows)
    page+='</section><section><h2>Development checks · last 30 days</h2>'
    page+=table(["Operation","Status","Runs","Seconds","Items"],[
        [r["kind"],r["status"],number(r["runs"]),number(r["seconds"]),number(r["items"])]
        for r in store.operations()])
    page+='</section><section><h2>Native PC benchmark</h2>'
    report=numeric_report("lumi-pc-report.json");live=report.get("live_benchmark")
    if isinstance(live,dict):
        page+=table(["Metric","Full","Compact"],[
            ["Reported input tokens",number(live.get("baseline_input_tokens")),number(live.get("compact_input_tokens"))],
            ["Correct answers",number(live.get("baseline_correct")),number(live.get("compact_correct"))],
            ["Elapsed seconds",number(live.get("baseline_seconds")),number(live.get("compact_seconds"))]])
        page+=f'<p>Measured input change: {esc(pct(live.get("input_reduction_pct")))}; quality pass: {esc(live.get("quality_passed") is True)}. Local model counters only.</p>'
    else:
        page+='<p>Live Ollama sample not verified on this machine.</p>'
    page+='</section><section><h2>Selected CLI-session A/B reports</h2><p>Only explicit same-task log comparisons. Cache counters differ by provider; no subscription quota claims.</p>'
    rows=[]
    for agent in ("claude","codex"):
        comparison=numeric_report(f"usage-comparison-{agent}.json")
        a,b=comparison.get("baseline"),comparison.get("optimized")
        if isinstance(a,dict) and isinstance(b,dict):
            valid=comparison.get("comparison_valid") is True and comparison.get("same_task_attested") is True
            rows.append([agent,number(a.get("input_tokens")),number(b.get("input_tokens")),
                         number(a.get("cached_input_tokens")),number(b.get("cached_input_tokens")),
                         pct(comparison.get("input_reduction_pct")) if valid else "unverified"])
    page+=table(["Agent","Before input","After input","Before cache read","After cache read","Change reduction"],rows)
    if not rows: page+='<p>No local CLI-session comparison imported.</p>'
    page+='</section></body></html>'
    target=home()/"dashboard.html"
    atomic_write_text(target,page)
    return target
