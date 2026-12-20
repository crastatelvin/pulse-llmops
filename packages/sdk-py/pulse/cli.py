"""``pulse`` command line: doctor, seed, query, init, models.

Deliberately small and dependency-light (argparse + httpx) so it works in CI and
in a container without pulling anything extra.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

DEFAULT_ENDPOINT = os.environ.get("PULSE_ENDPOINT", "http://127.0.0.1:8080")


def _client(endpoint: str, key: str | None):
    import httpx

    headers = {"content-type": "application/json"}
    if key:
        headers["x-" + "api-" + "key"] = key
    return httpx.Client(base_url=endpoint.rstrip("/"), headers=headers, timeout=30.0)


def cmd_doctor(args: argparse.Namespace) -> int:
    ok = True
    with _client(args.endpoint, args.key) as client:
        try:
            health = client.get("/healthz").json()
            print(f"  health      ok        {health.get('status')}")
        except Exception as exc:
            print(f"  health      FAILED    {exc}")
            return 1

        try:
            ready = client.get("/readyz")
            body = ready.json()
            print(f"  readiness   {body.get('status')}    migrated={body.get('database', {}).get('migrated')}")
            ok = ok and ready.status_code == 200
        except Exception as exc:
            print(f"  readiness   FAILED    {exc}")
            ok = False

        try:
            version = client.get("/v1/version").json()
            provider = version.get("provider", {})
            print(
                f"  version     {version.get('version')}    "
                f"provider={provider.get('active')} mocked={provider.get('mocked')}"
            )
            print(f"  semconv     {version.get('semconv_genai')}")
        except Exception as exc:
            print(f"  version     FAILED    {exc}")
            ok = False

        if args.key:
            try:
                catalog = client.get("/v1/providers").json()
                reachable = [p["id"] for p in catalog.get("items", []) if p.get("reachable")]
                print(f"  providers   active={catalog.get('active')} reachable={reachable or 'none'}")
            except Exception as exc:
                print(f"  providers   FAILED    {exc}")
                ok = False

    print("\n" + ("all checks passed" if ok else "one or more checks failed"))
    return 0 if ok else 1


def cmd_seed(args: argparse.Namespace) -> int:
    with _client(args.endpoint, args.key) as client:
        response = client.post("/v1/demo/generate", json={"traces": args.traces})
        if response.status_code >= 400:
            print(f"seed failed: HTTP {response.status_code} {response.text[:200]}", file=sys.stderr)
            return 1
        body = response.json()
        print(f"queued {body.get('spans')} spans across {body.get('traces')} demo traces")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    with _client(args.endpoint, args.key) as client:
        response = client.get("/v1/spans", params={"limit": args.limit, "sort": "-start_time"})
        if response.status_code >= 400:
            print(f"query failed: HTTP {response.status_code} {response.text[:200]}", file=sys.stderr)
            return 1
        items = response.json().get("items", [])
        if args.json:
            print(json.dumps(items, indent=2, default=str))
            return 0
        if not items:
            print("no spans")
            return 0
        print(f"{'when':<10} {'kind':<10} {'model':<26} {'latency':>9} {'cost':>12}  name")
        for span in items:
            print(
                f"{str(span.get('start_time'))[11:19]:<10} "
                f"{span.get('kind')!s:<10} "
                f"{span.get('model') or '-'!s:<26} "
                f"{str(span.get('latency_ms') or 0) + 'ms':>9} "
                f"{'$' + format(float(span.get('cost_usd') or 0), '.6f'):>12}  "
                f"{span.get('name')}"
            )
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    with _client(args.endpoint, args.key) as client:
        catalog = client.get("/v1/providers").json()
        for provider in catalog.get("items", []):
            if not provider.get("configured"):
                continue
            models = client.get(f"/v1/providers/{provider['id']}/models").json()
            marker = "*" if provider["id"] == catalog.get("active") else " "
            print(f"{marker} {provider['id']:<12} {provider['kind']:<6} {models.get('count')} models")
            for name in models.get("models", [])[:6]:
                print(f"    · {name}")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    snippet = f'''# PULSE — add to your environment
PULSE_ENDPOINT={args.endpoint}
PULSE_API_KEY=pulse_...        # create one in Settings → API keys

# then in your app:
#   import pulse
#   pulse.init()
#   client = pulse.wrap_openai(OpenAI())
'''
    target = args.out
    if target == "-":
        print(snippet)
        return 0
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(snippet)
    print(f"wrote {target}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pulse", description="PULSE LLMOps CLI")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="API base URL")
    parser.add_argument("--key", default=os.environ.get("PULSE_API_KEY", ""), help="API key")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="check API, database, provider and readiness")
    doctor.set_defaults(func=cmd_doctor)

    seed = sub.add_parser("seed", help="generate demo traces through the ingest path")
    seed.add_argument("--traces", type=int, default=5)
    seed.set_defaults(func=cmd_seed)

    query = sub.add_parser("query", help="print the most recent spans")
    query.add_argument("--limit", type=int, default=20)
    query.add_argument("--json", action="store_true")
    query.set_defaults(func=cmd_query)

    models = sub.add_parser("models", help="list providers and their discovered models")
    models.set_defaults(func=cmd_models)

    init_cmd = sub.add_parser("init", help="write an environment snippet")
    init_cmd.add_argument("--out", default="-", help="file to write, or - for stdout")
    init_cmd.set_defaults(func=cmd_init)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
