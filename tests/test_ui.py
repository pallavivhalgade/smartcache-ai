"""HTTP contracts that prevent broken UI modules and ambiguous controls."""

from html.parser import HTMLParser
from collections import Counter

from fastapi.testclient import TestClient
from app.main import app


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.scripts = []
        self.references = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "id" in values:
            self.ids.append(values["id"])
        if "for" in values:
            self.references.append(values["for"])
        if tag == "use" and values.get("href", "").startswith("#"):
            self.references.append(values["href"][1:])
        if tag == "script":
            self.scripts.append(values)


def test_workspace_controls_labels_and_svg_ids_are_unambiguous():
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        page = Page()
        page.feed(response.text)
        assert not [name for name, count in Counter(page.ids).items() if count > 1]
        assert set(page.references) <= set(page.ids)
        assert any(script.get("type") == "module" and script.get("src") == "/static/app.js" for script in page.scripts)


def test_preview_es_module_is_served_with_browser_compatible_mime_type():
    with TestClient(app) as client:
        response = client.get("/static/preview.mjs")
        assert response.status_code == 200
        assert "javascript" in response.headers["content-type"]
        assert response.headers["cache-control"] == "no-store"


def test_dashboard_has_infrastructure_positioning_and_no_internal_faq_label():
    with TestClient(app) as client:
        page = client.get("/").text
        assert "faq" not in page.casefold()
        assert "Public demo tenant" in page
        assert "Cache overview" in page
        assert 'id="view-evaluation"' in page
        assert 'id="overview-latencies"' in page
        assert 'href="/docs"' in page


def test_isolation_view_has_a_live_check_and_states_its_single_workspace_scope():
    with TestClient(app) as client:
        page = client.get("/").text
        assert 'id="view-isolation"' in page and 'id="check-isolation"' in page
        assert "two real tenants and separate restricted logins" in page
        assert "Customer sign-in, onboarding and private company switching are not available yet." in page
        assert 'id="compare-companies"' in page
        for company in ("northstar","harbor"):
            assert f'id="{company}-policy"' in page and f'id="{company}-cache"' in page
        assert "Harbor Outfitters" in page and "No AI calls" in page


def test_public_ui_does_not_route_api_requests_to_a_local_server():
    with TestClient(app) as client:
        for path in ("/","/static/app.js"):
            body = client.get(path).text.lower()
            assert "http://localhost" not in body and "http://127.0.0.1" not in body
            assert "https://localhost" not in body and "https://127.0.0.1" not in body


def test_dashboard_distinguishes_actual_usage_from_cache_savings():
    with TestClient(app) as client:
        page=client.get("/").text
        for identifier in ("metric-calls-made","metric-tokens-used","metric-calls-saved","metric-tokens-saved"):
            assert f'id="{identifier}"' in page
        assert "AI calls made" in page and "Provider tokens used" in page
        assert "0 saved can still mean AI calls were made" in page
        assert "Missing usage is shown as unavailable" in page


def test_main_chat_has_both_company_choices_and_a_browser_compatible_workspace_module():
    with TestClient(app) as client:
        page=client.get("/").text
        assert 'id="company-switcher"' in page
        assert 'data-company="northstar"' in page and 'data-company="harbor"' in page
        assert page.index('id="company-switcher"') < page.index('<section class="metrics"')
        module=client.get("/static/workspaces.mjs")
        assert module.status_code==200 and "javascript" in module.headers["content-type"]


def test_evaluation_lab_matches_recorded_diagnostic():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    report = json.loads((root / "evaluation/minilm_diagnostic_summary.json").read_text())
    expected = {}
    for item in report["summary"]:
        row = expected.setdefault(str(item["threshold"]), {}).setdefault(
            item["mode"], {"cases": 0, "correct_hits": 0, "incorrect_hits": 0})
        for key in row:
            row[key] += item[key]
    with TestClient(app) as client:
        module = client.get("/static/benchmark.mjs")
        assert module.status_code == 200
        assert "javascript" in module.headers["content-type"]
        data = json.loads(module.text.split("export const BENCHMARK = ", 1)[1].rstrip().removesuffix(";"))
        assert data == expected
        page = client.get("/").text
        for threshold in data:
            assert f'value="{threshold}"' in page
        assert 'id="view-overview" class="view"' in page
        assert 'id="view-playground" class="view" hidden' in page
