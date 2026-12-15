"""Read-only HTTPS hosted checks; no model requests or secret output."""

import json
import argparse
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from scripts.configure_hosted import read_env
from scripts.deployment_target import linked_target, credential_files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="The verified HTTPS Vercel URL returned by deployment")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = linked_target(root)
    _, runtime_path = credential_files(root, target)
    url = args.url
    if not url and target.project_id == "prj_vN7bYtIKTvy0fTJC8DYFLzRe3gG2":
        url = "https://smartcache-ai.vercel.app"
    if not url:
        parser.error("Supply the verified new deployment URL; no old-account URL is assumed")
    parsed_url = urlsplit(url)
    if (parsed_url.scheme != "https" or not parsed_url.hostname or not parsed_url.hostname.endswith(".vercel.app")
            or parsed_url.username or parsed_url.password or parsed_url.port or parsed_url.query or parsed_url.fragment
            or parsed_url.path not in ("", "/")):
        parser.error("Use the HTTPS Vercel origin returned by deployment")
    url = url.rstrip("/")
    values = read_env(runtime_path)
    observations = {}
    for path in ("/health", "/ready", "/status"):
        request = Request(url + path,
                          headers={"Authorization": "Bearer " + values["SMARTCACHE_API_KEY"]})
        try:
            with urlopen(request, timeout=30) as response:
                status, body = response.status, response.read()
                reason = response.headers.get("X-SmartCache-Readiness")
        except HTTPError as error:
            status, body = error.code, error.read()
            reason = error.headers.get("X-SmartCache-Readiness")
        except Exception:
            raise SystemExit("Hosted HTTPS probe failed; credentials withheld.") from None
        try:
            parsed = json.loads(body)
            observations[path] = {"http_status": status,
                                   "body": {key: parsed[key] for key in ("status", "mode", "detail", "provider", "provider_configured", "semantic_enabled", "hosting") if key in parsed}}
            if reason:
                observations[path]["readiness_reason"] = reason
        except (ValueError, TypeError):
            raise SystemExit("Hosted probe returned a non-JSON response; check Vercel access protection.") from None
    output = {"url": url, "project_id": target.project_id, "paid_api_calls": 0, "checks": observations}
    (root / "evaluation/hosted_checks.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2))
    if observations["/health"]["http_status"] != 200:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
