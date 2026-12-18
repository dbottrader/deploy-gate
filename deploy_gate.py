#!/usr/bin/env python3
"""deploy_gate.py — a single gated deploy entry point for a Cloudflare Worker.

Published by ASIN-HHC (https://asin-hhc.org) after the deploy war of
2026-12-17, when parallel build lines deployed the same single-file Worker
from stale source snapshots and silently deleted each other's routes and
bindings all night. See INCIDENT-2026-12-17.md in this repository.

Why a gate: a Worker upload replaces the ENTIRE worker — code, static
assets, bindings, compatibility settings. Cloudflare serves only the last
upload. There is no merge, no conflict warning, and no error. If two
deploy lines (two humans, CI + a laptop, or two AI agents) each build from
the snapshot they started with, the second deploy silently erases
everything the first one shipped since that snapshot. The convention
"always build from the newest source" fails the first time someone is
in a hurry. This gate makes the discipline mechanical:

  a. Exclusive lockfile. A second deploy while one is in flight fails
     loudly. A lock older than 30 minutes is stale and still blocks
     unless --break-lock "reason" is given (the break is logged).
  b. Base-version gate. The source must declare the version it is and
     the live version it was built from (see DECLARING VERSIONS below).
     The deploy refuses unless declared_base == the live version
     reported by your site's status endpoint AND declared_new is
     exactly one step above it.
  c. Bindings carried forward. The live binding set is read from the
     Cloudflare API and every non-secret binding is carried into the
     upload metadata verbatim (secrets are not part of upload metadata
     and survive untouched). Bindings are part of a Worker version:
     an upload whose metadata omits a binding deletes it. An optional
     required-bindings floor (JSON file) restores — loudly — any
     required binding a previous bad deploy dropped, and hard-stops if
     a required binding is live with different parameters.
  d. Post-deploy route verification. After the upload, the gate waits
     for the status endpoint to report the new version, then checks
     every route in the manifest file (path + expected HTTP status).
     Any failure prints in red and the deploy is reported FAILED,
     never "done".
  e. Append-only deploy log. Every run — deploy, dry-run, refusal,
     lock-break — appends a line to the log.

DECLARING VERSIONS
  Put one marker line near the top of your worker source:

      // deploy-gate: version=3.708 base=3.707

  (A legacy header form is also recognised:
  `// <script-name> v3.708 (date): ... Base v3.707.`)
  If your source file is named like `worker.v3.708.js`, the filename
  version must match the declared version too.

CONFIGURATION (flags override environment variables):
  CLOUDFLARE_API_TOKEN   API token with Workers Scripts edit permission
  CLOUDFLARE_ACCOUNT_ID  Cloudflare account id
  DEPLOY_GATE_SITE_URL   e.g. https://example.com (status endpoint base)
  DEPLOY_GATE_SCRIPT     Worker script name on Cloudflare

Usage:
  deploy_gate.py worker.v3.708.js --script-name my-worker \
      --site-url https://example.com [--dry-run] [--builder NAME] \
      [--break-lock "reason"] [--required-bindings floor.json] \
      [--manifest route-manifest.txt] [--status-path /status.json] \
      [--version-key worker_version]

--dry-run performs the lock + gate + bindings checks and prints what
WOULD be deployed and the manifest that WOULD be verified, uploading
nothing.

Requires Python 3.9+, no third-party packages.
"""
import argparse, json, os, re, socket, sys, time, urllib.request, urllib.error, uuid

API = "https://api.cloudflare.com/client/v4"
LOCK_STALE_SECONDS = 30 * 60

RED = "\033[1;31m"
RESET = "\033[0m"


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class Gate:
    def __init__(self, args):
        self.args = args
        self.builder = f"{args.builder}@{socket.gethostname()}"
        self.action = "DRY-RUN" if args.dry_run else "DEPLOY"
        self.lock_path = args.lock_file
        self.log_path = args.log_file
        self.token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
        self.account = args.account_id or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        self.script_name = args.script_name or os.environ.get("DEPLOY_GATE_SCRIPT", "")
        self.site = (args.site_url or os.environ.get("DEPLOY_GATE_SITE_URL", "")).rstrip("/")

    # ------------------------------------------------------------ log (e)
    def log_line(self, action, new_version, base_version, detail):
        entry = (f"| {now_iso()} | {self.builder} | {action} | "
                 f"{new_version or '-'} | {base_version or '-'} | {detail} |\n")
        if not os.path.exists(self.log_path):
            with open(self.log_path, "w") as f:
                f.write("# deploy log — appended by deploy_gate.py on every run\n\n")
                f.write("| time (UTC) | builder | action | new version | base | detail |\n")
                f.write("|---|---|---|---|---|---|\n")
        with open(self.log_path, "a") as f:
            f.write(entry)

    def fail(self, msg, new_version=None, base_version=None):
        print(f"{RED}DEPLOY REFUSED: {msg}{RESET}")
        self.log_line(self.action, new_version, base_version, f"REFUSED: {msg}")
        sys.exit(2)

    # ------------------------------------------------------------ lock (a)
    def acquire_lock(self, break_lock_reason):
        if os.path.exists(self.lock_path):
            try:
                with open(self.lock_path) as f:
                    lock = json.load(f)
                age = time.time() - lock.get("ts", 0)
                desc = (f"owner={lock.get('owner')} since={lock.get('iso')} "
                        f"(age {int(age)}s)")
            except Exception:
                lock, age, desc = {}, LOCK_STALE_SECONDS + 1, "unreadable lockfile"
            if age <= LOCK_STALE_SECONDS:
                self.fail(f"deploy lock is held ({desc}). Another deploy is in "
                          f"flight; wait for it to finish. Do NOT deploy around "
                          f"the lock.")
            if not break_lock_reason:
                self.fail(f"stale deploy lock ({desc}, >{LOCK_STALE_SECONDS // 60} "
                          f"min) still blocks. If the owner is truly gone, re-run "
                          f"with --break-lock \"reason\" (the break is logged).")
            print(f"{RED}BREAKING STALE LOCK ({desc}) — reason: {break_lock_reason}{RESET}")
            self.log_line("LOCK-BREAK", None, None,
                          f"stale lock by {lock.get('owner')}: {break_lock_reason}")
        with open(self.lock_path, "w") as f:
            json.dump({"owner": self.builder, "ts": time.time(),
                       "iso": now_iso(), "pid": os.getpid()}, f)

    def release_lock(self):
        try:
            with open(self.lock_path) as f:
                lock = json.load(f)
            if lock.get("owner") == self.builder and lock.get("pid") == os.getpid():
                os.remove(self.lock_path)
        except Exception:
            pass

    # ------------------------------------------------------------ versions (b)
    @staticmethod
    def parse_version(v):
        m = re.fullmatch(r"(\d+)\.(\d+)", v.strip())
        if not m:
            raise ValueError(f"unparseable version: {v!r}")
        return int(m.group(1)), int(m.group(2))

    @classmethod
    def next_version(cls, v):
        major, minor = cls.parse_version(v)
        return f"{major}.{minor + 1}"

    def live_version(self):
        url = self.site + self.args.status_path
        req = urllib.request.Request(url, headers={"User-Agent": "deploy-gate/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())[self.args.version_key]

    def source_declarations(self, path):
        """Return (declared_new, declared_base) from the source header."""
        with open(path, "rb") as f:
            head = f.read(262144).decode("utf-8", "replace")
        m = re.search(r"deploy-gate:\s*version=(\d+\.\d+)\s+base=(\d+\.\d+)", head)
        if m:
            return m.group(1), m.group(2)
        m = re.search(r"// " + re.escape(self.script_name) + r" v(\d+\.\d+) \(", head)
        if not m:
            raise ValueError(
                "no version declaration found in the source's first 256 KB. "
                "Add a marker line: `// deploy-gate: version=X.Y base=A.B` "
                "stating the version this source is and the live version it "
                "was built from. Undeclared bases are how stale snapshots "
                "ship silently.")
        new = m.group(1)
        line = head[m.start():head.find("\n", m.start())]
        b = re.search(r"Base v(\d+\.\d+)", line)
        if not b:
            raise ValueError("the header changelog line does not declare "
                             "'Base vX.Y' — the build must state the base "
                             "version it was built from")
        return new, b.group(1)

    # ------------------------------------------------------------ bindings (c)
    def api_call(self, method, path, body=None, headers=None):
        req = urllib.request.Request(API + path, method=method, data=body)
        req.add_header("Authorization", f"Bearer {self.token}")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except Exception:
                return e.code, {}

    def live_bindings(self):
        s, r = self.api_call(
            "GET", f"/accounts/{self.account}/workers/scripts/{self.script_name}/settings")
        if s != 200:
            raise RuntimeError(f"get-settings returned {s}: {json.dumps(r)[:400]}")
        return r["result"]["bindings"], r["result"].get("compatibility_date", "2024-01-01")

    def merge_bindings(self, live, floor):
        """Carry every live non-secret binding forward verbatim; enforce the
        required floor. Returns (metadata_bindings, notes)."""
        carried, notes = [], []
        seen = {}
        for b in live:
            if b.get("type") == "secret_text":
                notes.append(f"secret {b.get('name')} not in upload metadata "
                             f"(secrets survive uploads untouched)")
                continue
            carried.append(dict(b))
            seen[b.get("name")] = b
        for name, want_def in (floor or {}).items():
            if name not in seen:
                carried.append(dict(want_def))
                notes.append(f"{RED}REQUIRED BINDING {name} MISSING from the live "
                             f"set — restored from the required-bindings floor. "
                             f"Its absence means a previous deploy dropped it.{RESET}")
            else:
                cur = {k: seen[name].get(k) for k in want_def if k in seen[name]}
                want = {k: want_def[k] for k in cur}
                if cur != want:
                    raise RuntimeError(
                        f"required binding {name} is live with different parameters "
                        f"({json.dumps(seen[name])}) than the floor "
                        f"({json.dumps(want_def)}). Hard stop: reconcile by hand.")
        return carried, notes

    # ------------------------------------------------------------ manifest (d)
    def load_manifest(self):
        routes = []
        with open(self.args.manifest) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                path, _, expect = line.partition(" ")
                routes.append((path, int(expect)))
        return routes

    def check_route(self, path, expect):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None
        req = urllib.request.Request(self.site + path, method="GET",
                                     headers={"User-Agent": "deploy-gate/1.0"})
        opener = urllib.request.build_opener(NoRedirect())
        try:
            with opener.open(req, timeout=30) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
        except Exception:
            return -1

    def verify_manifest(self, routes):
        failures = []
        for path, expect in routes:
            got = self.check_route(path, expect)
            if got != expect:
                failures.append((path, expect, got))
                print(f"{RED}  MANIFEST FAIL {path}: expected {expect}, got {got}{RESET}")
            else:
                print(f"  ok {path} -> {got}")
        return failures

    # ------------------------------------------------------------ main
    def run(self):
        args = self.args
        src = os.path.abspath(args.source)
        new_version = base_version = None
        if not self.token or not self.account or not self.script_name or not self.site:
            self.fail("configuration incomplete: CLOUDFLARE_API_TOKEN, "
                      "CLOUDFLARE_ACCOUNT_ID (or --account-id), --script-name and "
                      "--site-url are all required")
        self.acquire_lock(args.break_lock)
        try:
            # --- gate (b)
            try:
                new_version, base_version = self.source_declarations(src)
            except ValueError as e:
                self.fail(str(e))
            fname = re.search(r"\.v(\d+\.\d+)\.js$", src)
            if fname and fname.group(1) != new_version:
                self.fail(f"filename version {fname.group(1)} != declared "
                          f"version {new_version}", new_version, base_version)
            live = self.live_version()
            want_new = self.next_version(live)
            if base_version != live:
                self.fail(f"declared base v{base_version} != live worker v{live}. "
                          f"This source was built from a stale snapshot; deploying "
                          f"it would silently delete everything deployed since "
                          f"v{base_version}. Rebase onto the live v{live} source "
                          f"first.", new_version, base_version)
            if new_version != want_new:
                self.fail(f"declared new version v{new_version} != exactly one "
                          f"step above live (v{want_new})", new_version, base_version)
            print(f"GATE PASS: live v{live} | source declares base v{base_version}, "
                  f"new v{new_version} | {src} ({os.path.getsize(src)} B)")

            # --- bindings (c)
            floor = None
            if args.required_bindings:
                with open(args.required_bindings) as f:
                    floor = json.load(f)
            live_b, compat_date = self.live_bindings()
            try:
                merged, notes = self.merge_bindings(live_b, floor)
            except RuntimeError as e:
                self.fail(str(e), new_version, base_version)
            for n in notes:
                print("  binding:", n)
            meta = {"main_module": "worker.js", "compatibility_date": compat_date,
                    "bindings": merged}
            print(f"BINDINGS: {len(merged)} non-secret bindings will be sent: "
                  + ", ".join(f"{b['name']}({b['type']})" for b in merged))

            routes = self.load_manifest()
            if args.dry_run:
                print(f"DRY-RUN: would PUT {self.script_name} v{new_version} "
                      f"(base v{base_version}) with the metadata above, then verify "
                      f"{len(routes)} manifest routes:")
                for path, expect in routes:
                    print(f"  would check {path} -> {expect}")
                self.log_line("DRY-RUN", new_version, base_version,
                              f"gate PASS vs live v{live}; bindings {len(merged)}; "
                              f"manifest {len(routes)} routes; nothing uploaded")
                print("DRY-RUN PASS — nothing uploaded.")
                return 0

            # --- upload
            code = open(src, "rb").read()
            boundary = "----cfgate" + uuid.uuid4().hex
            parts = [
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"; filename=\"metadata.json\"\r\nContent-Type: application/json\r\n\r\n".encode()
                + json.dumps(meta).encode() + b"\r\n",
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"worker.js\"; filename=\"worker.js\"\r\nContent-Type: application/javascript+module\r\n\r\n".encode()
                + code + b"\r\n",
                f"--{boundary}--\r\n".encode(),
            ]
            s, r = self.api_call(
                "PUT", f"/accounts/{self.account}/workers/scripts/{self.script_name}",
                body=b"".join(parts),
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                         "User-Agent": "deploy-gate/1.0"})
            if s != 200:
                self.fail(f"upload returned {s}: {json.dumps(r)[:400]}",
                          new_version, base_version)
            print(f"UPLOADED v{new_version} (deployment "
                  f"{r.get('result', {}).get('id', '?')})")

            # --- wait for the new version to serve, then verify (d)
            for _ in range(18):
                time.sleep(5)
                try:
                    if self.live_version() == new_version:
                        break
                except Exception:
                    pass
            else:
                self.fail(f"status endpoint still not reporting v{new_version} "
                          f"90s after upload", new_version, base_version)
            failures = self.verify_manifest(routes)
            if failures:
                detail = ("MANIFEST FAILED: " + "; ".join(
                    f"{p} expected {e} got {g}" for p, e, g in failures))
                print(f"{RED}DEPLOY FAILED — v{new_version} is live but the route "
                      f"manifest failed. This deploy is NOT done. {detail}{RESET}")
                self.log_line("DEPLOY", new_version, base_version, detail)
                return 3
            print(f"DEPLOY DONE: v{new_version} live, manifest "
                  f"{len(routes)}/{len(routes)} PASS.")
            self.log_line("DEPLOY", new_version, base_version,
                          f"manifest PASS {len(routes)}/{len(routes)}")
            return 0
        finally:
            self.release_lock()


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(
        description="Single gated deploy entry point for a Cloudflare Worker.")
    ap.add_argument("source", help="worker source file, e.g. worker.v3.708.js")
    ap.add_argument("--script-name", default=None,
                    help="Worker script name (or DEPLOY_GATE_SCRIPT)")
    ap.add_argument("--site-url", default=None,
                    help="public base URL serving the status endpoint "
                         "(or DEPLOY_GATE_SITE_URL)")
    ap.add_argument("--account-id", default=None,
                    help="Cloudflare account id (or CLOUDFLARE_ACCOUNT_ID)")
    ap.add_argument("--status-path", default="/status.json",
                    help="path of the JSON status endpoint that reports the "
                         "live version (default /status.json)")
    ap.add_argument("--version-key", default="worker_version",
                    help="JSON key in the status endpoint holding the live "
                         "version (default worker_version)")
    ap.add_argument("--manifest", default=os.path.join(here, "route-manifest.txt"),
                    help="route manifest file (default: route-manifest.txt "
                         "beside this script)")
    ap.add_argument("--required-bindings", default=None,
                    help="JSON file mapping binding name -> binding object: "
                         "the floor of bindings that must survive every deploy")
    ap.add_argument("--lock-file", default=os.path.join(here, ".deploy.lock"))
    ap.add_argument("--log-file", default=os.path.join(here, "deploy-log.md"))
    ap.add_argument("--builder", default=os.environ.get("USER", "unknown"),
                    help="builder identity recorded in the lock and deploy log")
    ap.add_argument("--dry-run", action="store_true",
                    help="run lock + gate + bindings checks, print the plan, "
                         "upload nothing")
    ap.add_argument("--break-lock", metavar="REASON", default=None,
                    help="break a stale (>30 min) lock; the reason is logged")
    args = ap.parse_args()
    return Gate(args).run()


if __name__ == "__main__":
    sys.exit(main())
