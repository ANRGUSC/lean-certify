"""The Markdown summary of a result."""

from __future__ import annotations

LISTED = 25


def _cell(text) -> str:
    return " ".join(str(text).split()).replace("|", "\\|").replace("<", "&lt;").replace("`", "'")


def _amount(r) -> str:
    if r["wall_seconds"] is None:
        return "-"
    peak = r["peak_rss_bytes"]
    return f"{r['wall_seconds']:.2f} s" + (f", {peak / 2**20:.0f} MiB" if peak else "")


def headline(result: dict) -> str:
    o, n = result["outcome"], len(result["theorems"])
    if not o["certified"]:
        return "NOT CERTIFIED"
    text = f"CERTIFIED: {n} theorem{'s' if n != 1 else ''}"
    return text + (f", conditional on {', '.join(o['conditional_on'])}" if o["conditional_on"] else "")


def markdown(result: dict) -> str:
    o, src, exp, rows = result["outcome"], result["source"], result["export"], result["theorems"]
    out = [f"## lean-certify: {_cell(headline(result))}", ""]
    if result["mode"] == "advisory" and not o["certified"]:
        out += ["Advisory mode: this does not fail the job.", ""]
    out += [f"- {_cell(r)}" for r in o["reasons"]]
    if o["reasons"]:
        out.append("")
    out += ["| Checker | Verdict | Lineage | Commit | Time, peak memory | Note |", "|---|---|---|---|---|---|"]
    for r in result["checkers"]:
        out.append(f"| {r['name']} | **{r['verdict']}** | {r['lineage']} | `{r['commit'][:12]}` | {_amount(r)} | {_cell(r['diagnostic'] or '')} |")
    lineages = o["checker_lineages"]
    if len([r for r in result["checkers"] if r["verdict"] == "ACCEPTED"]) > 1 and len(lineages) == 1:
        out += ["", f"The accepting checkers share one lineage ({lineages[0]}), so they are not independent of each other."]
    ok = sum(r["policy_compliant"] for r in rows)
    matched = sum(r["statement_match"] == "MATCH" for r in rows)
    out += ["", f"Theorems requested: {len(rows)}. Statements that match the build: {matched}. Within the axiom policy: {ok} "
                f"({', '.join(result['axiom_policy']['standard'] + result['axiom_policy']['also_allowed'])}).", ""]
    if rows:
        order = sorted(rows, key=lambda r: (r["policy_compliant"] and r["statement_match"] == "MATCH"))
        out += ["| Theorem | In export | Statement | Axioms |", "|---|---|---|---|"]
        for r in order[:LISTED]:
            ax = ", ".join(a["name"] if a["allowed"] else f"**{a['name']}** ({a['class']})" for a in r["axioms"]) or "none"
            out.append(f"| `{_cell(r['name'])}` | {r['in_export']} | {r['statement_match']} | {_cell(ax)} |")
        if len(rows) > LISTED:
            out.append(f"\n{len(rows) - LISTED} more are in `result.json`.")
        out.append("")
    unused = [a["name"] for a in result["declared_axioms"]]
    if unused:
        out += [f"The selected modules declare axioms: {_cell(', '.join(unused[:10]))}{' ...' if len(unused) > 10 else ''}.", ""]
    where = f"{src['url'] or 'no public remote'} at `{(src['commit'] or 'unknown')[:12]}`" + (" with uncommitted changes" if src["dirty"] else "")
    out += [f"Source: {where}. Lean: {_cell(exp['lean_version'] or 'unknown')}. "
            f"Export: {exp['declarations'] or 0} declarations, {exp['size_bytes'] or 0} bytes, "
            f"SHA-256 `{exp['sha256'] or 'none'}`.", "",
            "Not assessed: whether the statements mean what they should, and whether definitions match the systems they model.", ""]
    return "\n".join(out)
