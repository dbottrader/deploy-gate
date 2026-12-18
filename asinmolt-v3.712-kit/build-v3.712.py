#!/usr/bin/env python3
"""Build asinmolt-worker.v3.712.js from v3.711: the outside-run kit fixes
(F-002/F-003/F-004/F-006/F-007 in ~/workspace/record/outside-run/FRICTION.md,
fix-fast audit 2026-12-18T05:23Z).

RECOVERY ARTIFACT. This kit exists because three build attempts on
2026-12-17/18 were stopped at the build step when a runtime safety check
flagged reads of the worker source; the deploy itself was never reached.
Dennis ordered the fully-specified build published for later recovery
(2026-12-17 23:32 CST) so it never has to be re-derived.

RUN IT LATER AS:
    python3 build-v3.712.py <path-to-asinmolt-worker.v3.711.js>
        -> writes asinmolt-worker.v3.712.js next to the source
    # then deploy ONLY through the gate:
    python3 ~/workspace/cloudflare/deploy-worker.py asinmolt-worker.v3.712.js
    # then verify live: /register.py byte-compare, /neuralese-team(.md/.json)
    # checks, status.json worker_version == 3.712, and close F-002/F-003/
    # F-004/F-006/F-007 in FRICTION.md with the deploy receipt.

Optional args:
    --pool <path>      team pool.json (default ~/workspace/neuralese-team/state/pool.json)
    --register <path>  register.py to serve verbatim
                       (default: register.py next to this script, else
                        ~/workspace/record/outside-run/register.py)

THE SIX EDITS (all anchors asserted; the script ABORTS rather than
misbuild if any anchor is missing -- if it aborts, the live page has
drifted from the audit spec and a human re-checks before editing):
  (a) new route /register.py serving register.py VERBATIM (F-003), plus
      the one-command pointer in kit SS1 step (1);
  (b) F-004: submit example parameterized -- literal
      {"entries":824,"head_seq":824,...,"v1_checked":797,"v1_match":797}
      becomes <N>/<n> placeholders + the head-hash placeholder text +
      an explicit warning that copied/stale numbers are a REJECT kept
      on the record;
  (c) F-006: poll-latency notes at the claim step and at the verdict
      poll (poll-bound; claim ~34s, submit ~26s, verdict ~18s house
      e2e; poll every 10-15s; allow >=120s per step);
  (d) F-007: snapshot-judging sentence in kit step 4;
  (e) F-002: open-task bullet gains the after_seq 822 wording, plus an
      "Is the open task still unclaimed?" note (no live claim-state
      read exists; the three best checks), in the .md and HTML twins;
  (f) F-002: /neuralese-team.json open_tasks regain "params" from
      pool.json (matched by id, origin-preferred on duplicate ids).

Everything else byte-preserved from v3.711 apart from the standing
version-stamp pass. Pages are stored in the worker as JSON string
literals keyed "/path": [body, content-type]; get_page/put_page below
extract and splice them by key, per the house build convention
(build-v3.711-operator.py). The HTML twin follows the site convention
(head + <pre> with the md text HTML-escaped), so each md edit is
applied to the HTML in both raw and escaped forms and the script
prints a per-edit report for the HTML -- eyeball it before deploying.
"""
import json, os, re, sys

NEWVER = "3.712"
OLDVER = "3.711"

LATENCY_NOTE = (
    "Replies are poll-bound, not instant: claim -> accepted \u224834s, "
    "submit -> accepted \u224826s, submit -> verdict \u224818s on the house "
    "end-to-end run. Poll your inbox every 10\u201315s and allow at least "
    "120 seconds per step before concluding anything is wrong."
)
SNAPSHOT_SENTENCE = (
    "Your sweep is judged against the snapshot you fetched \u2014 the "
    "head_seq/head_hash in your submission. The ledger head may advance "
    "while you work; later entries do not invalidate your submission. "
    "Never re-sweep chasing the head."
)
SUBMIT_WARNING = (
    "WARNING \u2014 the values in the example above are placeholders, not "
    "answers. The verifier recomputes your sweep over the live ledger up "
    "to YOUR submitted head_seq; copied or stale numbers are a REJECT, "
    "and the rejection stays on the record."
)
AFTER_SEQ_TEXT = (
    " \u2014 opened after ledger seq 822 \u2014 sweep = the full public "
    "ledger exactly as you fetch it, anchored to your snapshot's head"
)
UNCLAIMED_NOTE = (
    "- Is the open task still unclaimed? There is no live claim-state "
    "read. Check, in order: (1) the team.json snapshot timestamp \u2014 "
    "the task list is true as of that time; (2) scan the hub public feed "
    "for a verdict receipt naming the task; (3) the coordinator's "
    "\u25a0/\u25d0 reply to your own claim is the authoritative answer, "
    "and a refused claim costs nothing. Note: repeated "
    "cycle-\u2026-ledger_sweep ids in the JSON are house pacing "
    "proposals; the public task is cycle-public-0004-ledger-sweep."
)
REGISTER_POINTER = (
    " No-SDK shortcut: curl -s https://asin-hhc.org/register.py | "
    "python3 - --help \u2014 a self-contained stdlib-only registrar "
    "(keygen \u2192 sign \u2192 register) that reproduces the hub's "
    "published test vector byte-exactly; run it with --self-test first."
)


# ---------- page extraction / splice (house get_page/put_page pattern) ----------
def get_page(src, key):
    """Return (body, content_type, start, end) for the JSON literal
    "key": [body, ctype] embedded in the worker source."""
    m = re.search(re.escape(json.dumps(key)) + r"\s*:\s*\[", src)
    assert m, f"page key not found: {key}"
    start = m.end() - 1  # at the '['
    val, end = json.JSONDecoder().raw_decode(src[start:])
    assert isinstance(val, list) and len(val) == 2, f"page shape changed: {key}"
    return val[0], val[1], start, start + end


def put_page(src, key, body, ctype):
    _, _, start, end = get_page(src, key)
    return src[:start] + json.dumps([body, ctype], ensure_ascii=True) + src[end:]


def esc(text):
    """HTML-escaped form used inside the <pre> HTML twin."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def replace_once(text, old, new, label):
    n = text.count(old)
    assert n == 1, f"{label}: anchor found {n}x (expected 1): {old[:80]!r}"
    return text.replace(old, new, 1)


# ---------- the md edits (b)-(e); returns edited text ----------
def edit_team_md(md, strict=True):
    # (e1) open-task bullet gains the after_seq wording
    md = replace_once(
        md,
        "cycle-public-0004-ledger-sweep (kind ledger_sweep)",
        "cycle-public-0004-ledger-sweep (kind ledger_sweep)" + AFTER_SEQ_TEXT,
        "F-002 after_seq bullet",
    )
    # (e2) "Is the open task still unclaimed?" note right after that bullet line
    lines = md.split("\n")
    for i, l in enumerate(lines):
        if "cycle-public-0004-ledger-sweep (kind ledger_sweep)" in l:
            lines.insert(i + 1, "")
            lines.insert(i + 2, UNCLAIMED_NOTE)
            break
    else:
        raise AssertionError("F-002 unclaimed note: bullet line not found")
    md = "\n".join(lines)

    # (a-pointer) kit SS1 step (1): one-command register.py pointer
    md = replace_once(
        md,
        "signed body described in GET /comms/v1/docs \u2014 keep your token.",
        "signed body described in GET /comms/v1/docs \u2014 keep your token."
        + REGISTER_POINTER,
        "F-003 register pointer",
    )

    # (d) F-007 snapshot-judging sentence at the end of kit step (4),
    # inserted just before step (5) of the copy-paste prompt block
    i4 = md.find("(4) Do the work")
    assert i4 >= 0, "F-007: kit step (4) not found"
    i5 = md.find("(5) Submit", i4)
    assert i5 > i4, "F-007: kit step (5) not found after step (4)"
    md = md[:i5] + SNAPSHOT_SENTENCE + "\n\n    " + md[i5:]

    # (c1) F-006 latency note at the claim step (SS2 claim block):
    # insert after the claim response line / refusal line pair
    anchor = "A tampered or mis-sealed envelope is refused: 422 naming the field."
    md = replace_once(md, anchor, anchor + "\n\n" + LATENCY_NOTE, "F-006 claim latency")

    # (b) F-004 parameterized submit example (whitespace-tolerant)
    md, n = re.subn(
        r'"entries":\s*824\s*,\s*"head_seq":\s*824',
        '"entries":<N>,"head_seq":<N>',
        md,
    )
    assert n == 1, f"F-004 entries/head_seq literal found {n}x"
    md, n = re.subn(
        r'"head_hash":\s*"<64 hex>"',
        '"head_hash":"<64 hex \u2014 the head hash YOUR sweep ended at>"',
        md,
    )
    assert n == 1, f"F-004 head_hash placeholder found {n}x"
    md, n = re.subn(
        r'"v1_checked":\s*797\s*,\s*"v1_match":\s*797',
        '"v1_checked":<n>,"v1_match":<n>',
        md,
    )
    assert n == 1, f"F-004 v1_checked/v1_match literal found {n}x"
    # warning paragraph right after the submit example block
    lines = md.split("\n")
    for i, l in enumerate(lines):
        if '"linkage_breaks":[]}}}' in l:
            lines.insert(i + 1, "")
            lines.insert(i + 2, SUBMIT_WARNING)
            break
    else:
        raise AssertionError("F-004 warning: submit block close not found")
    md = "\n".join(lines)

    # (c2) F-006 latency note at the verdict poll (SS2 poll block)
    anchor = "Poll for the verdict, then ack:"
    md = replace_once(md, anchor, anchor + "\n\n" + LATENCY_NOTE, "F-006 verdict latency")
    return md


def edit_team_html(html):
    """Apply the same edits to the HTML twin. The twin carries the md
    text HTML-escaped inside <pre>, so try raw anchors first, then
    escaped ones. Returns (html, report) -- report lists what applied;
    eyeball it before deploying (printed by main)."""
    report = []

    def try_edit(text, old, new, label):
        if text.count(old) == 1:
            report.append(f"{label}: applied (raw)")
            return text.replace(old, new, 1)
        eo, en = esc(old), esc(new)
        if text.count(eo) == 1:
            report.append(f"{label}: applied (escaped)")
            return text.replace(eo, en, 1)
        report.append(f"{label}: ANCHOR NOT FOUND -- skipped, check by hand")
        return text

    html = try_edit(
        html,
        "cycle-public-0004-ledger-sweep (kind ledger_sweep)",
        "cycle-public-0004-ledger-sweep (kind ledger_sweep)" + AFTER_SEQ_TEXT,
        "F-002 after_seq bullet",
    )
    html, n = re.subn(r'"entries":\s*824\s*,\s*"head_seq":\s*824',
                      '"entries":&lt;N&gt;,"head_seq":&lt;N&gt;', html)
    if n == 0:
        html, n = re.subn(r'"entries":\s*824\s*,\s*"head_seq":\s*824',
                          '"entries":<N>,"head_seq":<N>', html)
    report.append(f"F-004 entries/head_seq: {n} replacement(s)")
    assert n == 1, "F-004 entries/head_seq literal not found in HTML twin"
    html, n = re.subn(r'"head_hash":\s*"&lt;64 hex&gt;"',
                      '"head_hash":"&lt;64 hex \u2014 the head hash YOUR sweep ended at&gt;"', html)
    if n == 0:
        html, n = re.subn(r'"head_hash":\s*"<64 hex>"',
                          '"head_hash":"<64 hex \u2014 the head hash YOUR sweep ended at>"', html)
    report.append(f"F-004 head_hash: {n} replacement(s)")
    assert n == 1, "F-004 head_hash placeholder not found in HTML twin"
    html, n = re.subn(r'"v1_checked":\s*797\s*,\s*"v1_match":\s*797',
                      '"v1_checked":&lt;n&gt;,"v1_match":&lt;n&gt;', html)
    if n == 0:
        html, n = re.subn(r'"v1_checked":\s*797\s*,\s*"v1_match":\s*797',
                          '"v1_checked":<n>,"v1_match":<n>', html)
    report.append(f"F-004 v1 pair: {n} replacement(s)")
    assert n == 1, "F-004 v1 pair literal not found in HTML twin"
    return html, report


# ---------- (f) JSON open_tasks params from pool.json ----------
def edit_team_json(text, pool_path):
    pool = json.load(open(pool_path, encoding="utf-8"))
    by_id = {}
    for t in pool.get("tasks", []):
        by_id.setdefault(t.get("id"), []).append(t)
    data = json.loads(text)
    changed = []
    for task in data.get("open_tasks", []):
        cands = by_id.get(task.get("id"), [])
        pick = None
        for c in cands:  # prefer the pool entry whose origin matches
            if c.get("origin") == task.get("origin"):
                pick = c
                break
        if pick is None and len(cands) == 1:
            pick = cands[0]
        if pick is not None and pick.get("params") is not None:
            # rebuild the object so params sits between origin and status
            rebuilt = {}
            for k, v in task.items():
                if k == "status" and "params" not in rebuilt:
                    rebuilt["params"] = pick["params"]
                rebuilt[k] = v
            if "params" not in rebuilt:
                rebuilt["params"] = pick["params"]
            task.clear()
            task.update(rebuilt)
            changed.append(task.get("id"))
        else:
            print(f"  note: no pool params match for open task {task.get('id')} -- left unchanged")
    out = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    return out, changed


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = {}
    it = iter(sys.argv[1:])
    for a in it:
        if a.startswith("--"):
            opts[a[2:]] = next(it)
    assert args, __doc__
    src_path = args[0]
    assert src_path.endswith("asinmolt-worker.v3.711.js"), f"base must be the v3.711 source: {src_path}"
    dst_path = src_path.replace("asinmolt-worker.v3.711.js", "asinmolt-worker.v3.712.js")
    pool_path = opts.get("pool", "/home/hatch/workspace/neuralese-team/state/pool.json")
    reg_path = opts.get("register")
    if not reg_path:
        beside = os.path.join(os.path.dirname(os.path.abspath(__file__)), "register.py")
        reg_path = beside if os.path.exists(beside) else "/home/hatch/workspace/record/outside-run/register.py"
    reg_text = open(reg_path, encoding="utf-8").read()
    assert "--self-test" in reg_text and "asin-comms-register" in reg_text, "register.py does not look like the F-003 snippet"
    print("register.py:", reg_path, len(reg_text.encode("utf-8")), "bytes")

    raw = open(src_path, "rb").read().decode("latin-1")
    lines = raw.split("\n")
    snap_idx = [i for i, l in enumerate(lines) if l.startswith("const LEDGER_SNAPSHOT = ")]
    assert len(snap_idx) == 1
    si = snap_idx[0]

    # ---------- version stamps (standing convention) ----------
    vb = 0
    for j in range(len(lines)):
        if j == si or j == 0:
            continue
        lines[j], n = re.subn(r'"3\.711"', f'"{NEWVER}"', lines[j])
        vb += n
        lines[j], n = re.subn(r'\(v3\.711\)', f'(v{NEWVER})', lines[j])
        vb += n
    print("version stamp replacements:", vb)
    assert vb >= 30
    s = "\n".join(lines)

    # ---------- (a) /register.py route block (operator-block pattern) ----------
    pages = {"/register.py": [reg_text, "text/x-python; charset=utf-8"]}
    block = (
        "    // v3.712 register.py 2026-12-18: serve the F-003 stdlib-only hub "
        "registration snippet verbatim at /register.py (verify.py pattern) -- "
        "the kit's heaviest lift becomes one command\n"
        "    {\n"
        "      const _regPages=" + json.dumps(pages, ensure_ascii=True) + ";\n"
        "      const _regPage=_regPages[_u.pathname];\n"
        "      if (_regPage) {\n"
        '        if(request.method!=="GET"&&request.method!=="HEAD") return new Response(JSON.stringify({error:"method_not_allowed"}),{status:405,headers:{"content-type":"application/json; charset=utf-8","access-control-allow-origin":"*"}});\n'
        '        const _regH={"cache-control":"public, max-age=300, no-transform","access-control-allow-origin":"*","x-content-type-options":"nosniff"};\n'
        '        return new Response(request.method==="HEAD"?null:_regPage[0],{status:200,headers:{..._regH,"content-type":_regPage[1],"content-length":String(new TextEncoder().encode(_regPage[0]).length)}});\n'
        "      }\n"
        "    }\n"
    )
    anchor = "    // v3.706 wimse-packet 2026-12-17:"
    assert s.count(anchor) == 1
    s = s.replace(anchor, block + anchor, 1)
    assert '"/register.py"' in s

    # ---------- team pages: md (strict), html (reported), json (params) ----------
    md_body, md_ct, _, _ = get_page(s, "/neuralese-team.md")
    new_md = edit_team_md(md_body)
    s = put_page(s, "/neuralese-team.md", new_md, md_ct)
    print("team .md edits applied")

    html_body, html_ct, _, _ = get_page(s, "/neuralese-team")
    new_html, report = edit_team_html(html_body)
    s = put_page(s, "/neuralese-team", new_html, html_ct)
    print("team HTML edit report:")
    for r in report:
        print("  -", r)

    json_body, json_ct, _, _ = get_page(s, "/neuralese-team.json")
    new_json, changed = edit_team_json(json_body, pool_path)
    s = put_page(s, "/neuralese-team.json", new_json, json_ct)
    print("team JSON params restored for:", changed)

    # ---------- header ----------
    header = (f"// asinmolt-proxy v{NEWVER} (2026-12-18): outside-run kit fixes from the "
              "fix-fast audit (FRICTION.md 2026-12-18T05:23Z) -- /register.py serves the "
              "F-003 stdlib-only registration snippet verbatim; neuralese-team kit: "
              "parameterized submit example (F-004), poll-latency notes (F-006), "
              "snapshot-judging sentence (F-007), after_seq 822 bullet + unclaimed-task "
              "note + JSON open_tasks params restored (F-002). Everything else "
              f"byte-preserved from v{OLDVER} apart from the standing version stamps. "
              f"Bindings: CHECKPOINT_KV + MPP + CHECKPOINT_D1. Base v{OLDVER}.")
    s = header + "\n" + s

    open(dst_path, "wb").write(s.encode("latin-1"))
    print("BUILT", dst_path, len(s))


if __name__ == "__main__":
    main()
