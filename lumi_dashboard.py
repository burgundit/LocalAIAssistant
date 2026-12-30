"""Local HTML report containing only aggregate numeric usage and budget values."""
import html

from lumi_queue import home
from lumi_cloud import period
from local_assistant import atomic_write_text


def write_dashboard(store):
    rows=store.metrics()
    fields=("mode","runs","baseline","delivered","input_tokens","output_tokens","cache_hits")
    values=[]
    for row in rows:
        baseline,delivered=row["baseline"],row["delivered"]
        reduction=f"{100*(1-delivered/baseline):.1f}%" if baseline and delivered is not None else "—"
        values.append("<tr>"+"".join("<td>"+html.escape(str(row.get(k) if row.get(k) is not None else "—"))+"</td>" for k in fields)
                      +"<td>"+reduction+"</td></tr>")
    budget=store.budget_status(period())
    page="""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lumi usage</title><style>body{max-width:1000px;margin:32px auto;padding:16px;font:16px system-ui;color:#163246;background:#f7fafc}
table{width:100%;border-collapse:collapse}th,td{text-align:right;padding:12px;border-bottom:1px solid #b9c7cf}th:first-child,td:first-child{text-align:left}
main{overflow:auto}p{line-height:1.5}</style><h1>Lumi usage and token budget</h1>
<p>Local only. Pack figures are estimates; live benchmark and provider rows are reported token counts. No question, source, project path or API secret is recorded here.</p>"""
    page+=f'<p>UTC daily budget: {budget["used_or_reserved"]:,} reserved/used of {budget["cap"]:,}. Remaining {budget["remaining"]:,}.</p>'
    page+="<main><table><thead><tr>"+"".join("<th>"+html.escape(x)+"</th>" for x in (*fields,"reduction"))+"</tr></thead><tbody>"+"".join(values)+"</tbody></table></main>"
    target=home()/"dashboard.html"
    atomic_write_text(target,page)
    return target
