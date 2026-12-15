"""One explicitly approved Groq FAQ request. Never invoked by automated tests."""

import argparse
import json
from pathlib import Path
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from app.exact_cache import public_answers
from app.llm import load_faq
from scripts.configure_hosted import read_env
from scripts.deployment_target import linked_target, credential_files

QUESTION = "How do I return unworn shoes?"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="The verified Vercel deployment origin")
    parser.add_argument("--approved-one-free-request", action="store_true")
    args = parser.parse_args()
    if not args.approved_one_free_request:
        parser.error("Explicit approval for one real free-quota request is required")
    target_url = urlsplit(args.url)
    if (target_url.scheme != "https" or not target_url.hostname or not target_url.hostname.endswith(".vercel.app")
            or target_url.username or target_url.password or target_url.port or target_url.query or target_url.fragment
            or target_url.path not in ("", "/")):
        parser.error("Use only the verified HTTPS Vercel origin")
    root = Path(__file__).resolve().parents[1]
    target = linked_target(root)
    _, runtime = credential_files(root, target)
    key = read_env(runtime)["SMARTCACHE_API_KEY"]
    opener = build_opener(NoRedirect())
    def send(path, data=None):
        request = Request(args.url.rstrip("/") + path, data=data,
                          headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with opener.open(request, timeout=55) as response:
            return response.status, json.loads(response.read())
    report = {"url": args.url, "project_id": target.project_id, "ask_requests": 0,
              "approval": "User confirmed Groq Free plan and one short request", "success": False}
    try:
        _, status = send("/status")
        if not (status.get("mode") == "live" and status.get("provider") == "groq"
                and status.get("provider_configured") is True and status.get("semantic_enabled") is False):
            raise ValueError("Groq exact-only configuration is not ready")
        code, ready = send("/ready")
        if code != 200 or ready.get("status") != "ready":
            raise ValueError("Hosted database readiness failed")
        report["ask_requests"] = 1
        started = perf_counter()
        code, answer = send("/ask", json.dumps({"question": QUESTION}).encode("utf-8"))
        report.update(http_status=code, wall_ms=round((perf_counter()-started)*1000, 3),
                      model=answer.get("model"), server_elapsed_ms=answer.get("elapsed_ms"),
                      answer_returned=isinstance(answer.get("answer"), str) and bool(answer["answer"].strip()),
                      cache_status=answer.get("cache_status"), cache_reason=answer.get("cache_reason"),
                      actual_generation_tokens=answer.get("usage"), request_id=answer.get("request_id"))
        report["matches_approved_faq"] = answer.get("answer", "").strip() == public_answers(load_faq())[QUESTION]
        report["success"] = code == 200 and report["answer_returned"] and answer.get("model") not in (None, "offline-demo", "offline-preview")
        report["fresh_generation_confirmed"] = report["success"] and answer.get("cache_status") not in ("exact_hit", "semantic_hit")
    except HTTPError as error:
        report.update(http_status=error.code, error="Controlled HTTP failure; no automatic retry")
    except Exception as error:
        report.update(error=f"Preflight or request failed ({type(error).__name__}); credentials withheld; no retry")
    output = json.dumps(report, indent=2)
    (root / "evaluation/live_smoke.json").write_text(output + "\n", encoding="utf-8")
    print(output)
    if not report["success"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
