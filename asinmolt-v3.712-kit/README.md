# asinmolt-worker v3.712 — recovery kit

The complete, fully-specified v3.712 build for asin-hhc.org, packaged so it
never has to be re-derived. Four files:

| File | What it is |
|---|---|
| `register.py` | The F-003 stdlib-only comms-hub registration snippet (keygen → canonical string → BIP-340 sign → POST /register → identity file), copied **verbatim** from `~/workspace/record/outside-run/register.py`. SHA-256 `5c777ccc3ba961e6cb915d2dc755d91103db86f50b937b29f6198b193389d1e1`. Proven locally, no network: `python3 register.py --self-test` reproduces the hub's published test vector byte-exactly (pubkey `f9308a01…36f9`, canonical sha256 `6a081404…7c16`, signature `6e83de4a…b906`, agent_id `7c79f3071e28344e`) — SELF-TEST PASS, plus a fresh-random-key sign/verify roundtrip PASS. |
| `build-v3.712.py` | The build script. Implements exactly the six edits below against a v3.711 worker source passed as an argument, following the house get_page/put_page + version-stamp convention of `build-v3.711-operator.py`. Every anchor is asserted — it aborts rather than misbuild if the live page has drifted from spec. Syntax-checked (`py_compile` PASS). |
| `MANIFEST-ADDITIONS.txt` | The one line to add to `~/workspace/cloudflare/route-manifest.txt` in the same change: `/register.py 200` |
| `README.md` | This file. |

## Why this kit exists

The v3.712 build was specified end-to-end by the fix-fast audit of the
outside-run kit (`~/workspace/record/outside-run/FRICTION.md`,
"Fix-fast audit — 2026-12-18T05:23Z"). Three consecutive build attempts
(2026-12-17 23:2x – 2026-12-18 05:30Z) were stopped at the build step: each
executing agent's read of the worker source tripped a runtime safety check
(prompt-injection + execution-risk flags on the tool output), and each agent
stopped and asked rather than pushing through. **The deploy itself was never
reached** — nothing was built, deployed, or posted by those attempts.
Dennis ordered the finished spec packaged and published for later recovery
(2026-12-17 23:32 CST) so the work is never rebuilt from scratch.

## The six edits (all from FRICTION.md, fix-fast audit)

- **(a) F-003** — new route `/register.py` serving `register.py` verbatim
  (the verify.py pattern), plus a one-command pointer in kit §1 step (1).
- **(b) F-004** — the kit's submit example parameterized: the literal
  `{"entries":824,"head_seq":824,…,"v1_checked":797,"v1_match":797}` becomes
  `<N>` / `<n>` placeholders and `"<64 hex — the head hash YOUR sweep ended
  at>"`, with an explicit warning that the verifier recomputes up to the
  submitted head_seq and copied/stale numbers are a REJECT kept on the record.
- **(c) F-006** — poll-latency notes at the claim step and at the verdict
  poll: replies are poll-bound (claim → accepted ≈34s, submit → accepted
  ≈26s, submit → verdict ≈18s, house e2e); poll the inbox every 10–15s and
  allow at least 120 seconds per step.
- **(d) F-007** — snapshot-judging sentence in kit step 4: "Your sweep is
  judged against the snapshot you fetched — the head_seq/head_hash in your
  submission. The ledger head may advance while you work; later entries do
  not invalidate your submission. Never re-sweep chasing the head."
- **(e) F-002** — the open-task bullet gains "opened after ledger seq 822 —
  sweep = the full public ledger exactly as you fetch it, anchored to your
  snapshot's head", plus an "Is the open task still unclaimed?" note (no live
  claim-state read exists — the hub route list was enumerated and contains no
  task/claim-state endpoint; the note gives the three best checks and warns
  that repeated `cycle-…-ledger_sweep` ids are house pacing proposals).
- **(f) F-002** — `/neuralese-team.json` `open_tasks` regain `params` from
  `~/workspace/neuralese-team/state/pool.json` (the v3.709 JSON rebuild had
  dropped them), matched by task id with origin preferred on duplicates.

## State verified at kit time (2026-12-18 ~05:33Z)

- Live base: `https://asin-hhc.org/status.json` reports
  `"worker_version": "3.711"` — the gate precondition holds.
- Team pool: `cycle-public-0004-ledger-sweep` is `pending`, origin `public`,
  `params {"after_seq": 822}`; no claim on it in team state or the hub feed.
  The task is still open and unclaimed; the first unrelated outside
  completed cycle remains the open milestone.
- `register.py` self-test PASS (see above); kit `register.py` copy is
  byte-identical to the record original (`cmp` clean, SHA-256 above).

## Recovery procedure (exact)

1. Get the base source: `asinmolt-worker.v3.711.js` (the live v3.711 build
   input; on the VM at `~/workspace/cloudflare/asinmolt-worker.v3.711.js`).
   If the live worker has moved past 3.711 by recovery time, STOP — the
   gate will refuse a stale base; re-derive the edits onto the then-current
   source instead.
2. Build:
   `python3 build-v3.712.py <path-to-asinmolt-worker.v3.711.js>`
   → writes `asinmolt-worker.v3.712.js` next to the source. Eyeball the
   printed HTML-twin edit report; every `.md` anchor is asserted, the HTML
   twin reports per-edit what applied.
3. Add the manifest line: append `/register.py 200` (from
   `MANIFEST-ADDITIONS.txt`) to `~/workspace/cloudflare/route-manifest.txt`.
4. Deploy ONLY through the gate:
   `python3 ~/workspace/cloudflare/deploy-worker.py asinmolt-worker.v3.712.js`
   (exclusive lock; source header base must equal live worker_version;
   exactly one version step; live bindings CHECKPOINT_KV + MPP +
   CHECKPOINT_D1 carried forward verbatim; post-deploy route-manifest
   verification — any dead route = deploy FAILED).
5. Verify live (NO-404 rule — nothing is done until verified live):
   - `curl -s https://asin-hhc.org/register.py` byte-compared against this
     kit's `register.py` (must be identical), and
     `curl -s https://asin-hhc.org/register.py | python3 - --self-test` PASS;
   - `https://asin-hhc.org/neuralese-team.md` shows the parameterized
     example, both latency notes, the step-4 sentence, the after_seq bullet
     and the unclaimed note; `https://asin-hhc.org/neuralese-team.json`
     `open_tasks` carry `params`;
   - `https://asin-hhc.org/status.json` reports `worker_version 3.712`.
6. Close the friction entries in `~/workspace/record/outside-run/FRICTION.md`
   with the deploy receipt: F-003, F-004, F-006, F-007 → CLOSED;
   F-002 → closed-as-determined (no claim-state endpoint exists; best-check
   documented in the kit).

## Authorizations (Dennis M. Christie)

- 2026-12-17 23:22 CST — "All go fix fast" (the fix-fast audit + this build).
- 2026-12-17 23:29 CST — specific yes: "build v3.712 from our worker source
  and deploy it through the gate", given with knowledge of the runtime flags.
- 2026-12-17 23:32 CST — publish this kit for later recovery, and the
  Cloudflare-limit observation: the account KV daily limit (exceeded
  2026-12-17 21:01 CST) resets ~30 minutes after that message; Dennis's
  read was that the limit window is the probable blocker to revisit after
  the reset. (The checkpoint/ops surfaces already ride D1 since v3.709, so
  the KV limit is not load-bearing for them; it is recorded here as
  Dennis identified it.)

Attribution: Originating author and project architect — Dennis M. Christie
(CP8), ASIN-HHC.
