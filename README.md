# deploy-gate

**We broke our own site with parallel deploys — repeatedly, in one night. This is the error, and the gate that fixes it. Free to use.**

On 2026-12-17, several parallel build lines (AI agents, in our case) deployed the same single-file Cloudflare Worker from stale source snapshots. Cloudflare serves only the last upload, so every deploy silently deleted the other lines' routes and bindings. No deploy ever returned an error. Every loss was found later, by re-checking live routes. The full story is in [INCIDENT-2026-12-17.md](INCIDENT-2026-12-17.md).

The fix is a single deploy gate — a lock, a base-version check, bindings carried forward, and a post-deploy route verification — made **mechanical**, because the written convention ("always build from the newest source") failed twice in the same night.

## The failure pattern

1. Your Worker is one artifact. An upload replaces **all** of it: code, static assets, bindings, compatibility settings. Cloudflare's own docs put it plainly — a version captures the complete state of the Worker, and by default `wrangler deploy`, Workers Builds and the Script Upload API each create a version and deploy it to 100% of traffic.
2. Two deploy lines work in parallel — two developers, CI plus a laptop, a human plus an agent. Each builds from the snapshot they started with.
3. Line A ships a new route. Line B, working from an older snapshot that doesn't have the route, ships an unrelated fix. **Line A's route is gone.** If B's upload metadata omits a binding A added, the binding is gone too. Nothing errors. Nothing warns.
4. You find out when a user, a monitor, or a manual re-check hits a 404 — or when a background job that depended on the dropped binding starts failing.

**Who it bites:** anyone with more than one deploy path to the same Worker — multiple developers, CI + manual deploys, monorepo automations, and (increasingly) teams running several AI coding agents against one production Worker. The more productive the parallel lines are, the faster they erase each other.

## The fix

`deploy_gate.py` is the only door. Every deploy goes through it, and it refuses to be hurried:

| Mechanism | What it enforces |
|---|---|
| **Exclusive lock** | One deploy at a time. A second attempt fails loudly; a stale lock (>30 min) still blocks unless explicitly broken with a logged reason. |
| **Base-version gate** | The source declares the version it is and the live version it was built from (`// deploy-gate: version=3.708 base=3.707`). Deploy refuses unless *declared base == the version actually live* and *new version == live + exactly one step*. A stale snapshot cannot ship, full stop. |
| **Bindings carried forward** | The live binding set is read from the Cloudflare API and carried into the upload metadata verbatim. An optional required-bindings floor restores — loudly — any required binding a previous bad deploy dropped, and hard-stops if one is live with different parameters. |
| **Route-manifest verification** | After the upload, once the status endpoint reports the new version, every route in `route-manifest.txt` must return its expected HTTP status. Any failure prints in red and the deploy is reported **FAILED**, never "done". |
| **Append-only deploy log** | Every run — deploy, dry-run, refusal, lock-break — is logged. |

And one process rule, learned the hard way: after any deploy, re-verify the *other* lines' newest routes, not just your own. Per-line verification is how overwrites stay invisible.

## Use it

Requires Python 3.9+ (standard library only) and a Cloudflare API token with Workers Scripts edit permission.

```sh
export CLOUDFLARE_API_TOKEN=...        # never commit this
export CLOUDFLARE_ACCOUNT_ID=...

# 1. Add the version marker to your worker source, stating the live
#    version you built from:
#      // deploy-gate: version=3.708 base=3.707

# 2. Copy route-manifest.example.txt to route-manifest.txt and list
#    YOUR critical routes.

# 3. Dry-run first: lock + gate + bindings checks, nothing uploaded.
python3 deploy_gate.py worker.v3.708.js \
    --script-name my-worker \
    --site-url https://example.com \
    --manifest route-manifest.txt \
    --dry-run

# 4. Deploy.
python3 deploy_gate.py worker.v3.708.js \
    --script-name my-worker \
    --site-url https://example.com \
    --manifest route-manifest.txt \
    --builder your-name
```

Your site needs one small thing: a public status endpoint that reports the live worker version as JSON (ours is `/status.json` with a `worker_version` key — both are configurable with `--status-path` / `--version-key`). That endpoint is what the gate checks the declared base against, and what it watches after upload to know the new version is serving.

Optional: `--required-bindings floor.json` — a JSON map of binding name → binding object that must survive every deploy.

### GitHub Actions variant

[`.github/workflows/deploy-worker.yml`](.github/workflows/deploy-worker.yml) wires the same gate into CI:

- A **concurrency group** (`deploy-production`, `cancel-in-progress: false`) serializes deploys: one running, one waiting, never cancelled mid-upload.
- A **base-version check step** fails the run before upload if the source's declared base doesn't match the live version.
- The **gate script** then does the full lock/gate/bindings/upload/verify pass, and a manifest failure fails the workflow.

Note the boundary: Actions concurrency serializes CI runs against *each other*. It does nothing about a manual deploy from a stale checkout, which is exactly the case the base-version gate exists for. Use both.

## Tools and references

Discovered and checked while building this — the pieces that genuinely fit, and what each does and doesn't cover:

- **Cloudflare Workers — Versions & Deployments / Deployment management** (official docs): a version captures code, assets, bindings and settings; `wrangler versions upload` can upload a version *without* deploying it, and `wrangler versions deploy` / gradual deployments can stage traffic splits and rollbacks. Useful primitives — but nothing in the default path checks that your source is based on what's live. <https://developers.cloudflare.com/workers/versions-and-deployments/deployment-management>
- **GitHub Actions — `concurrency`**: one running job/workflow per group plus at most one pending; with `cancel-in-progress: false` deploys queue instead of overlapping. The standard mechanism for serialized CI deploys, used in the workflow above. Guides: <https://www.mdmhost.com/guides/github-actions-concurrency-prevent-overlapping-deploys> · <https://www.warpbuild.com/answers/how-do-i-limit-a-workflow-to-one-run-at-a-time> · reference notes at <https://runs-on.com/github-actions/concurrency/>
- **This gate** covers the gap neither of the above reaches: stale-base sources, manual/agent deploys outside CI, dropped bindings, and proof after the fact that the routes you care about are actually alive.

## Provenance

This is the generalized, standalone version of the gate that runs in production at [asin-hhc.org](https://asin-hhc.org) (ASIN-HHC), published the same night as the incident, at the founder's direction, for everyone's reference. The production original differs only in configuration (site URL, script name, binding floor, credential plumbing).

## License

MIT — see [LICENSE](LICENSE). Take it, adapt it, ship safer.
