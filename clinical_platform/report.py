"""One self-contained HTML page summarising a run. It contains totals only."""
from html import escape

_STYLE = """body{font:16px/1.5 system-ui,sans-serif;max-width:860px;margin:40px auto;padding:0 20px;
color:#1b2430}h1{font-size:26px}h2{font-size:19px;margin-top:36px}table{border-collapse:collapse;
width:100%}th,td{padding:7px 10px;border-bottom:1px solid #d9dee5;text-align:left}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}.answer{font-size:52px;font-weight:700;
margin:0}.note{color:#55606e}"""


def _table(headers: list[str], rows: list[list]) -> str:
    def cell(tag, value):
        number = isinstance(value, int)
        return f"<{tag}{' class=n' if number else ''}>{f'{value:,}' if number else escape(str(value))}</{tag}>"
    numeric = [bool(rows) and isinstance(v, int) for v in (rows[0] if rows else headers)]
    head = "".join(f"<th{' class=n' if n else ''}>{escape(h)}</th>" for h, n in zip(headers, numeric))
    body = "".join("<tr>" + "".join(cell("td", v) for v in row) + "</tr>" for row in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def render(summary: dict) -> str:
    answer, audit = summary["answer"], summary["privacy_audit"]
    shown = answer["count"] if answer["status"] == "ok" else answer["reason"]
    rows = [[r["file"], r["read"], r["kept"], r["rejected"], r["removed"]] for r in summary["rows"]]
    rules = [[r["file"], r["action"], r["rule"].replace("_", " "), r["rows"]] for r in summary["rules"]]
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Pipeline report</title>
<style>{_STYLE}</style><h1>Pipeline report</h1>
<p>Patients aged 18 or over when they started metformin, with type 2 diabetes, who had at least one
HbA1c above 5.7% on a later day:</p><p class="answer">{escape(str(shown))}</p>
<h2>Every row accounted for</h2>
{_table(["File", "Read", "Kept", "Rejected", "Removed as repeats"], rows)}
<h2>What each rule did</h2>
<p class="note">Rejected and removed rows are left out. Repaired and flagged rows are kept.</p>
{_table(["File", "Action", "Rule", "Rows"], rules)}
<h2>Privacy leak check</h2>
<p>Searched {audit["columns_searched"]} published text columns for {audit["identifiers_searched"]:,}
original identifiers. Leaks found: {audit["leaks"]}. The dataset is only published when this is zero.</p>
</html>"""
