"""Render a local Crash Lab result as a standalone, inert HTML document.

The report is a view of supplied observations, not an attestation of their
origin. No external assets, scripts, executable markup, or arbitrary URLs.
"""
import html
import json
from collections import Counter, defaultdict


_STATUS = {"pass": ("PASS", "pass"), "mismatch": ("MISMATCH", "mismatch"),
           "error": ("ERROR", "error")}


def _text(value):
    value = str(value).encode("utf-8", "backslashreplace").decode("utf-8")
    return html.escape(value, quote=True)


def _json(value):
    return _text(json.dumps(value, indent=2, ensure_ascii=True, sort_keys=True))


def _same_json(left, right):
    # Python equality equates True/1; compare the JSON types as well.
    return (json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True))


def _status(value):
    label, css = _STATUS.get(value, ("UNKNOWN", "unknown"))
    return '<span class="badge %s"><i aria-hidden="true"></i>%s</span>' % (css, label)


def _producer(row):
    return row["producer_variant"], row["producer_sha"]


def _consumer(row):
    return row["consumer"], row["consumer_variant"], row["consumer_sha"]


def _short_sha(sha):
    return '<code class="sha" title="%s">%s</code>' % (_text(sha), _text(str(sha)[:12]))


def _full_sha(sha):
    return '<code class="full-sha">%s</code>' % _text(sha)


def _passed(case):
    return (case.get("status") == "pass" and "actual" in case and "expected" in case
            and _same_json(case["actual"], case["expected"]))


def _case_equal(left, right):
    return (left.get("id") == right.get("id") and
            "input" in left and "input" in right and
            "expected" in left and "expected" in right and
            _same_json(left["input"], right["input"]) and
            _same_json(left["expected"], right["expected"]))


def _mismatch(case):
    return (case.get("status") == "mismatch" and "input" in case and
            "expected" in case and "actual" in case and
            not _same_json(case["expected"], case["actual"]))


def _first_mismatch(rows):
    # The v1 manifest calls the release head and the existing consumer base.
    # Prefer that cross-version comparison when it actually contains a mismatch.
    indexes = sorted(range(len(rows)), key=lambda i: (
        not (rows[i].get("producer_variant") == "head" and
             rows[i].get("consumer_variant") == "base"),
        rows[i].get("status") != "mismatch", i))
    for i in indexes:
        row = rows[i]
        # Only accept a counterexample that actually appears in the case list.
        candidate = row.get("counterexample") or {}
        cases = row.get("cases", [])
        for case in cases:
            if _mismatch(case) and candidate and _same_json(case, candidate):
                return i, row, case
        for case in cases:
            if _mismatch(case):
                return i, row, case
    return None


def _remedies(rows, baseline, target, producer_checks):
    """Find measured single-axis changes; don't infer a missing matrix cell.

    Compare complete case sets (candidate may have additional passing cases),
    including input and expected output. Both producer smoke checks must pass.
    These are observations on exact source pairs, not causal certainties.
    """
    if producer_checks.get(_producer(baseline)) != "pass":
        return []
    standardized = (baseline["producer_variant"] == "head" and
                    baseline["consumer_variant"] == "base")
    found = {}
    for i, row in enumerate(rows):
        if row.get("status") != "pass" or producer_checks.get(_producer(row)) != "pass":
            continue
        old_p, old_c = _producer(baseline), _consumer(baseline)
        new_p, new_c = _producer(row), _consumer(row)
        if new_c[0] != old_c[0]:
            continue
        if (old_p == new_p and old_c[2] != new_c[2] and
                (not standardized or new_c[1] == "head")):
            axis = "Consumer change"
        elif (old_c == new_c and old_p[1] != new_p[1] and
              (not standardized or new_p[0] == "compatible")):
            axis = "Producer change"
        else:
            continue
        cases = row.get("cases", [])
        if axis in found or not cases or not all(_passed(case) for case in cases):
            continue
        if not all(any(_case_equal(before, after) for after in cases)
                   for before in baseline.get("cases", [])):
            continue
        match = next((case for case in cases if _case_equal(target, case)), None)
        if match is not None:
            found[axis] = (axis, i, row, match)
    return [found[axis] for axis in ("Producer change", "Consumer change") if axis in found]


def _source(row):
    return ('<div class="source-grid"><div><span class="label mono">Producer</span>'
            '<strong>%s</strong>%s</div><div><span class="label mono">Consumer · %s</span>'
            '<strong>%s</strong>%s</div></div>' %
            (_text(row["producer_variant"]), _full_sha(row["producer_sha"]),
             _text(row["consumer"]), _text(row["consumer_variant"]), _full_sha(row["consumer_sha"])))


def _json_block(label, value, css=""):
    return '<div class="value %s"><div class="label">%s</div><pre>%s</pre></div>' % (css, label, _json(value))


def _case_output(case):
    if case.get("status") == "error":
        return ('<div class="value output-error"><div class="label">Execution error</div>'
                '<pre>%s</pre></div>' % _text(case.get("error") or "No valid result reported."))
    if "actual" not in case:
        return '<div class="value"><div class="label">Actual output</div><pre>Not reported</pre></div>'
    return _json_block("Actual output", case["actual"],
                       "actual-pass" if case.get("status") == "pass" else "actual-mismatch")


def _case_detail(case):
    body = _json_block("Input", case.get("input"))
    body += '<div class="outputs">' + _json_block("Expected output", case.get("expected")) + _case_output(case) + '</div>'
    return ('<details class="case"%s><summary><code>%s</code>%s</summary>%s</details>' %
            (" open" if case.get("status") != "pass" else "", _text(case.get("id", "(unnamed case)")),
             _status(case.get("status")), body))


def _matrix(rows, checks):
    if not rows:
        return '<p class="empty">No comparisons recorded.</p>'
    producers = list(dict.fromkeys([_producer(row) for row in rows] + list(checks)))
    consumers = list(dict.fromkeys(_consumer(row) for row in rows))
    lookup = defaultdict(list)
    for i, row in enumerate(rows):
        lookup[(_consumer(row), _producer(row))].append((i, row))
    columns = ['<th scope="col" class="axis"><span class="label">Consumer ↓</span>'
               '<span class="label">Producer →</span></th>']
    for producer in producers:
        variant, sha = producer
        smoke = checks.get(producer)
        columns.append('<th scope="col"><span class="variant">%s</span>%s'
                       '<span class="column-smoke">%s</span></th>' % (_text(variant), _short_sha(sha),
                       'Smoke ' + _status(smoke) if smoke in _STATUS else 'Smoke not recorded'))
    matrix = []
    for consumer in consumers:
        name, variant, sha = consumer
        cells = ['<th scope="row" class="axis"><span class="variant">%s</span>'
                 '<span class="consumer-variant">%s</span>%s</th>' % (_text(name), _text(variant), _short_sha(sha))]
        for producer in producers:
            entries = lookup[(consumer, producer)]
            if not entries:
                cells.append('<td><div class="cell not-run"><span>—</span><small>Not run</small></div></td>')
                continue
            links = []
            for i, row in entries:
                cases = row.get("cases", [])
                passed = sum(c.get("status") == "pass" for c in cases)
                css = _STATUS.get(row.get("status"), ("UNKNOWN", "unknown"))[1]
                links.append('<a class="cell %s" href="#row-%d">%s<small>%d / %d cases passed</small></a>' %
                             (css, i + 1, _status(row.get("status")), passed, len(cases)))
            cells.append('<td>%s</td>' % "".join(links))
        matrix.append('<tr>%s</tr>' % "".join(cells))
    return ('<div class="matrix-wrap" tabindex="0" role="region" aria-label="Scrollable compatibility matrix">'
            '<table aria-label="Compatibility matrix"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' %
            ("".join(columns), "".join(matrix)))


def _remedy_card(remedy):
    axis, i, row, match = remedy
    return ('<section class="remedy"><div class="remedy-head"><div><div class="label mono">Verified comparison</div>'
            '<h3>%s</h3></div>%s</div>%s%s<a class="plain-link" href="#row-%d">All case evidence ↓</a></section>' %
            (_text(axis), _status("pass"), _source(row), _json_block("After · actual output", match["actual"], "actual-pass"), i + 1))


def _baseline(rows, failed, case, checks):
    """Show an actual prior passing pair, not just an assumed healthy baseline."""
    if failed["producer_variant"] != "head" or failed["consumer_variant"] != "base":
        return ""
    for i, row in enumerate(rows):
        if (row["producer_variant"] != "base" or _consumer(row) != _consumer(failed)
                or row["producer_sha"] == failed["producer_sha"]
                or checks.get(_producer(row)) != "pass" or row.get("status") != "pass"):
            continue
        cases = row.get("cases", [])
        if not cases or not all(_passed(before) for before in cases):
            continue
        if not all(any(_case_equal(after, before) for before in cases)
                   for after in failed.get("cases", [])):
            continue
        match = next((before for before in cases if _case_equal(case, before)), None)
        if match is None:
            continue
        return ('<div class="baseline"><div><div class="label mono">Prior passing pair</div>'
                '<strong>%s × %s</strong>%s</div><div>%s</div>'
                '<a class="plain-link" href="#row-%d">Evidence ↓</a></div>' %
                (_text(row["producer_variant"]), _text(row["consumer_variant"]), _full_sha(row["producer_sha"]),
                 _status("pass"), i+1))
    return '<p class="empty">A prior passing base/base comparison for this input is not established by this report.</p>'


def _counterexample(rows, checks):
    example = _first_mismatch(rows)
    if example is None:
        errors = sum(row.get("status") == "error" for row in rows)
        message = ("No concrete output mismatch was recorded. Execution errors, if any, are not evidence of an output mismatch."
                   if errors else "No concrete output mismatch was recorded in the supplied cases.")
        return '<p class="empty">%s</p>' % message
    i, row, case = example
    remedies = _remedies(rows, row, case, checks)
    parts = [_baseline(rows, row, case, checks), '<div class="example"><div class="example-head"><div><div class="label mono">Observed counterexample</div>'
             '<h3>%s</h3></div>%s</div>%s%s<div class="outputs">%s%s</div>'
             '<a class="plain-link" href="#row-%d">All case evidence ↓</a></div>' %
             (_text(case["id"]), _status("mismatch"), _source(row), _json_block("Input", case["input"]),
              _json_block("Expected output", case["expected"]), _json_block("Before · actual output", case["actual"], "actual-mismatch"), i + 1)]
    if remedies:
        parts.append('<div class="remedies-head"><div><h3>Verified remedies</h3><p>One source changed at a time. The same input and expected output were exercised, all baseline cases were retained, and the reported checks passed.</p></div><code>%d observed</code></div>' % len(remedies))
        parts.append('<div class="remedies">%s</div>' % "".join(_remedy_card(remedy) for remedy in remedies))
    else:
        parts.append('<p class="empty">No verified one-axis remedy for this counterexample is established by the reported cases and producer checks.</p>')
    if row["producer_variant"] == "head" and row["consumer_variant"] == "base":
        observed = {remedy[0] for remedy in remedies}
        missing = [label for axis, label in (("Producer change", "compatible/base"), ("Consumer change", "head/head"))
                   if axis not in observed]
        if missing:
            parts.append('<p class="empty">No verified evidence for: %s.</p>' % _text(", ".join(missing)))
    return "".join(parts)


def _row_detail(i, row):
    cases = row.get("cases", [])
    passed = sum(case.get("status") == "pass" for case in cases)
    return ('<article class="detail" id="row-%d"><div class="detail-head"><div><div class="label mono">Comparison %02d</div>'
            '<h3>%s</h3><span class="muted">%d of %d cases passed</span></div>%s</div>%s%s</article>' %
            (i+1, i+1, _text(row["consumer"]), passed, len(cases), _status(row.get("status")), _source(row),
             "".join(_case_detail(case) for case in cases) or '<p class="empty">No individual cases recorded.</p>'))


def render_report(report: dict) -> str:
    """Return an HTML report. All dynamic content is escaped, even data in JSON.

    Source labels distinguish the intentional fixture from an ordinary local
    run. No claim is made about model quality or overall production readiness.
    """
    rows = report.get("rows", [])
    checks = {}
    for check in report.get("producer_checks", []):
        key = check["variant"], check["sha"]
        status = check.get("status")
        # Conflicting outcomes do not justify check-based remedy claims.
        checks[key] = status if key not in checks or checks[key] == status else "unknown"
    counts = Counter(row.get("status") for row in rows)
    title = _text(report.get("title", "Crash Lab"))
    fixture = report.get("source") == "synthetic"
    origin = "SYNTHETIC FIXTURE" if fixture else "TRUSTED LOCAL RUN"
    caption = ("Synthetic project and test inputs. This is a compatibility exercise, not a model benchmark."
               if fixture else "Outcomes from the supplied local run. These checks cover only their declared inputs and source pairs.")
    cards = ''.join('<div class="metric %s"><span class="label">%s</span><strong>%d</strong></div>' %
                    (css, name, counts[status]) for status, name, css in
                    (("pass", "Passed", "pass"), ("mismatch", "Output mismatches", "mismatch"), ("error", "Execution errors", "error")))
    unknown = len(rows) - sum(counts[status] for status in _STATUS)
    if unknown:
        cards += '<div class="metric"><span class="label">Unknown</span><strong>%d</strong></div>' % unknown
    producer_smokes = ''.join('<li><div><strong>%s</strong>%s</div>%s</li>' %
                              (_text(variant), _full_sha(sha), _status(status)) for (variant, sha), status in checks.items())
    producer_smokes = '<ul class="smokes">%s</ul>' % producer_smokes if producer_smokes else '<p class="empty">No producer smoke checks recorded.</p>'
    details = "".join(_row_detail(i, row) for i, row in enumerate(rows)) or '<p class="empty">No individual comparisons recorded.</p>'
    return ('''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; connect-src 'none'; object-src 'none'">
<meta name="referrer" content="no-referrer"><title>''' + title + ''' · Agent HQ Crash Lab</title><style>''' + _CSS + '''</style></head>
<body><header><div class="header"><div class="brand"><i aria-hidden="true"><b></b><b></b><b></b></i>Agent HQ<span class="slash">/</span><span>Crash Lab</span></div>
<div class="origin"><span class="dot"></span>''' + origin + '''</div></div></header>
<main><section class="hero"><div class="eyebrow mono">Compatibility report · Schema ''' + _text(report.get("schema", "unknown")) + '''</div>
<h1>''' + title + '''</h1><p>''' + caption + '''</p><div class="metrics"><div class="metric total"><span class="label">Comparisons</span><strong>''' + str(len(rows)) + '''</strong></div>''' + cards + '''</div></section>
<section aria-labelledby="matrix-title"><div class="heading"><div><div class="eyebrow mono">01 / Matrix</div><h2 id="matrix-title">Compatibility matrix</h2><p>Cross-check exact producer and consumer revisions. Select any result for the full evidence.</p></div>
<div class="legend">''' + _status("pass") + _status("mismatch") + _status("error") + '''</div></div>''' + _matrix(rows, checks) + '''</section>
<section aria-labelledby="counter-title"><div class="heading"><div><div class="eyebrow mono">02 / Evidence</div><h2 id="counter-title">What breaks, what works</h2><p>A recorded output mismatch and any measured one-axis remedies.</p></div></div>''' + _counterexample(rows, checks) + '''</section>
<section aria-labelledby="producer-title"><div class="heading"><div><div class="eyebrow mono">03 / Source</div><h2 id="producer-title">Producer smoke checks</h2></div></div>''' + producer_smokes + '''</section>
<section aria-labelledby="cases-title"><div class="heading"><div><div class="eyebrow mono">04 / Details</div><h2 id="cases-title">Case evidence</h2><p>PASS: observed output matched expected. MISMATCH: output differed. ERROR: execution did not yield a successful check.</p></div></div>''' + details + '''</section>
<footer><strong>Agent HQ / Crash Lab</strong><span>Offline report · SHA identifies source, not a signature of this report. Passing examples are not proof of general compatibility.</span></footer></main></body></html>''')


_CSS = r"""
:root{color-scheme:dark;--bg:#0b0c0e;--panel:#121518;--sheet:#171b1e;--line:#283036;--ink:#f3f5f4;--muted:#a3aeb1;--sub:#809097;--teal:#70d7bd;--red:#fa9a94;--green:#81dab2;--yellow:#f0c77b;--mono:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;--sans:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;--radius:14px}
*{box-sizing:border-box;min-width:0}html{scroll-behavior:smooth;scroll-padding-top:24px}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.53 var(--sans);-webkit-font-smoothing:antialiased}header{border-bottom:1px solid var(--line);background:#101215}main,.header{max-width:1280px;margin:auto;padding:0 36px}.header{height:64px;display:flex;align-items:center;justify-content:space-between;gap:12px}.brand{display:flex;gap:8px;align-items:center;font-weight:650;letter-spacing:-.02em;white-space:nowrap}.brand>i{background:#1b5b4e;display:grid;align-content:center;gap:3px;padding:7px;border-radius:8px;width:29px;height:29px;flex-shrink:0}.brand b{height:2.5px;background:#d7ffec;border-radius:3px;display:block}.brand b:nth-child(2){width:74%}.brand b:nth-child(3){width:50%}.slash{color:#576469; font-weight:400}.brand span:last-child{color:#c3cdce;font-weight:500}.origin,.mono{font-family:var(--mono)}.origin{font-size:10px;letter-spacing:.075em;color:#adbfb8;display:flex;align-items:center;gap:7px;white-space:nowrap}.dot{width:7px;height:7px;background:var(--teal);border-radius:50%;display:block;flex-shrink:0}.hero{padding:42px 0 0}.eyebrow{font-size:10px;text-transform:uppercase;letter-spacing:.12em;color:var(--teal);font-weight:700;margin-bottom:8px}h1,h2,h3,p{margin:0;overflow-wrap:anywhere}h1{font-size:clamp(34px,4.2vw,56px);line-height:1.04;letter-spacing:-.06em;font-weight:680;max-width:1050px;margin-bottom:13px}h2{font-size:27px;font-weight:635;letter-spacing:-.04em;line-height:1.16}h3{font-size:20px;letter-spacing:-.03em;line-height:1.22}.hero>p{max-width:770px;color:var(--muted);font-size:15px}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-top:27px}.metric{border:1px solid var(--line);background:var(--panel);border-radius:var(--radius);padding:17px 19px;display:flex;flex-direction:column;justify-content:space-between;gap:4px}.metric strong{font:500 42px/1.1 var(--mono);letter-spacing:-.08em}.metric.pass strong{color:var(--green)}.metric.mismatch strong{color:var(--red)}.metric.error strong{color:var(--yellow)}.label{display:block;color:var(--muted);font-size:12px;font-weight:550;overflow-wrap:anywhere}.label.mono{font-size:10px;text-transform:uppercase;letter-spacing:.075em}.heading{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin:36px 0 14px;flex-wrap:wrap}.heading p,.remedies-head p{color:var(--muted);margin-top:5px;font-size:13px;max-width:720px}.legend{display:flex;gap:9px;flex-wrap:wrap}.badge{display:inline-flex;align-items:center;gap:5px;font:650 10px/1.2 var(--mono);letter-spacing:.045em;white-space:nowrap;border-radius:5px;padding:4px 6px;background:#22292b;color:#b1bbbd}.badge i{width:6px;height:6px;border-radius:50%;background:currentColor;flex-shrink:0}.badge.pass{background:#17362a;color:var(--green)}.badge.mismatch{background:#442421;color:var(--red)}.badge.error{background:#3a2f1e;color:var(--yellow)}
.matrix-wrap{overflow:auto;border-radius:var(--radius);border:1px solid var(--line);background:var(--panel)}.matrix-wrap:focus-visible,summary:focus-visible,a:focus-visible{outline:2px solid var(--teal);outline-offset:-2px}table{width:100%;border-spacing:0;border-collapse:separate;table-layout:auto;font-size:13px}th,td{text-align:left;padding:9px;border-bottom:1px solid var(--line);vertical-align:middle}thead th{background:#181d20;font-weight:500;min-width:168px;vertical-align:top;padding:15px 13px}th.axis{position:sticky;left:0;background:#171b1e;z-index:1;min-width:155px;max-width:210px;border-right:1px solid var(--line);padding:14px 13px}thead th.axis{z-index:2}th.axis .label+ .label{margin-top:5px}tbody th{font-weight:450}tbody tr:last-child>*{border-bottom:none}.variant{display:block;font-weight:650;line-height:1.28;max-width:260px;overflow-wrap:anywhere}.consumer-variant{display:block;color:var(--muted);font-size:12px;margin-top:5px;max-width:220px;overflow-wrap:anywhere}.sha{display:block;font:10px/1.3 var(--mono);color:var(--sub);margin-top:5px;word-break:break-all}.column-smoke{display:flex;align-items:center;gap:4px;flex-wrap:wrap;color:var(--sub);font:10px/1.2 var(--mono);margin-top:10px}.column-smoke .badge{font-size:9px;padding:3px 4px}.cell{display:flex;flex-direction:column;gap:7px;align-items:flex-start;justify-content:center;min-height:77px;border:1px solid var(--line);padding:10px 12px;border-radius:8px;text-decoration:none;background:#1a2225;color:var(--muted);min-width:147px}.cell+.cell{margin-top:7px}.cell small{font-size:11px;color:var(--muted);white-space:nowrap}.cell.pass{background:#10231d;border-color:#26473b}.cell.mismatch{background:#261716;border-color:#673d39}.cell.error{background:#261f15;border-color:#544227}.cell.not-run{background:#141819;border-style:dashed;min-height:77px}.cell:hover{border-color:var(--teal)}.empty{color:var(--muted);padding:16px 0}.example,.remedy,.detail{border:1px solid var(--line);border-radius:var(--radius);background:var(--panel);padding:20px}.example{border-color:#66403c}.baseline{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;border:1px solid #26473b;border-radius:10px;padding:12px 16px;margin-bottom:10px;background:#10231d}.baseline strong{display:block;color:var(--ink);font-weight:550;margin-top:3px}.baseline .plain-link{margin-top:0}.example-head,.remedy-head,.detail-head,.remedies-head{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}.example-head h3,.remedy-head h3,.detail-head h3{margin-top:5px}.source-grid{border:1px solid var(--line);border-radius:9px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));background:#0e1214;margin:16px 0;overflow:hidden}.source-grid>div{padding:11px 13px}.source-grid>div+div{border-left:1px solid var(--line)}.source-grid strong{display:block;margin-top:4px;font-weight:550;overflow-wrap:anywhere}.full-sha{display:block;color:var(--sub);font:11px/1.4 var(--mono);overflow-wrap:anywhere;margin-top:4px}.outputs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.value{margin-top:9px;border:1px solid var(--line);border-radius:9px;background:#0e1214;overflow:hidden}.value .label{padding:8px 12px;border-bottom:1px solid var(--line);background:#171c1f}.value pre{font:12px/1.5 var(--mono);margin:0;padding:13px 12px;color:#dce7e4;white-space:pre-wrap;overflow-wrap:anywhere;max-height:430px;overflow:auto;tab-size:2}.value.actual-mismatch{border-color:#673d39}.value.actual-mismatch .label{background:#35211f;color:var(--red)}.value.actual-pass{border-color:#26473b}.value.actual-pass .label{color:var(--green);background:#17291f}.value.output-error .label{color:var(--yellow);background:#3a2f1e}.plain-link{display:inline-block;color:var(--teal);text-decoration:none;font-size:12px;font-weight:550;margin-top:12px;padding:4px 0}.plain-link:hover{text-decoration:underline}.remedies-head{margin:24px 0 10px;align-items:center}.remedies-head>code{flex-shrink:0;font:11px var(--mono);color:var(--teal);white-space:nowrap}.remedies{display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:10px}.remedy{border-color:#2a493d}.smokes{list-style:none;padding:0;margin:0;border:1px solid var(--line);border-radius:var(--radius);background:var(--panel)}.smokes li{padding:13px 18px;display:flex;justify-content:space-between;align-items:center;gap:12px;overflow-wrap:anywhere}.smokes li+li{border-top:1px solid var(--line)}.smokes strong{font-weight:600}.detail+.detail{margin-top:10px}.detail:target{border-color:var(--teal)}.muted{color:var(--muted);font-size:12px}.case{border:1px solid var(--line);border-radius:9px;overflow:hidden;padding:0 12px 0}.case+.case{margin-top:7px}.case[open]{padding-bottom:10px}.case summary{display:flex;min-height:42px;align-items:center;justify-content:space-between;gap:8px;cursor:pointer;list-style:none}.case summary::-webkit-details-marker{display:none}.case summary::before{content:'+';font:18px var(--mono);color:var(--sub)}.case[open] summary::before{content:'−'}.case summary code{flex:1;overflow-wrap:anywhere;color:var(--ink);font-size:12px}.case summary:hover code{color:var(--teal)}footer{display:flex;gap:8px;flex-direction:column;border-top:1px solid var(--line);padding:18px 0 42px;margin-top:38px;color:var(--sub);font-size:12px}footer strong{color:var(--muted);font-weight:550}
@media (max-width:720px){main,.header{padding-left:18px;padding-right:18px}.hero{padding-top:28px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:20px}.metric{padding:12px}.metric strong{font-size:33px}.heading{margin-top:30px}h2{font-size:24px}.example,.remedy,.detail{padding:13px}.remedies{grid-template-columns:minmax(0,1fr)}.remedies-head{flex-wrap:wrap}.outputs{grid-template-columns:minmax(0,1fr)}.source-grid{grid-template-columns:minmax(0,1fr);margin:12px 0}.source-grid>div+div{border-left:0;border-top:1px solid var(--line)}.header{gap:7px;height:56px}.origin{font-size:9px;letter-spacing:0}.brand{font-size:13px;gap:5px}.brand>i{width:23px;height:23px;padding:5px}.matrix-wrap{margin-right:0}th.axis{min-width:122px;max-width:150px;padding:11px}thead th{min-width:150px}}@media (max-width:370px){.brand .slash,.brand span:last-child{display:none}.header{padding:0 14px}.origin{white-space:normal}.remedies-head{flex-wrap:wrap}}@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}}@media print{body{background:#fff;color:#000}main{max-width:none;padding:15px}.panel,.example,.detail,.remedy,.matrix-wrap,.value{break-inside:avoid}header{background:#0e1114}a{color:inherit}}
"""
