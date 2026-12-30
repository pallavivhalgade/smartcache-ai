"""Real restricted login tests, including raw SQL with no application filters."""

from datetime import datetime, timedelta, timezone
import secrets
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from psycopg import sql
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.config import DatabaseSettings
from app.database import create_database_engine, session_scope, set_tenant
from app.manage import provision
from app.models import CacheEntry, PublicDemoBucket, RuntimeIdentity, Tenant
from app.operations import check_runtime, prune
from app.main import app
from app.security import authorize, reset_limiter


@pytest.fixture
def runtime(database_engine):
    tenant, other = uuid4(), uuid4()
    role, password = "sc_" + uuid4().hex, secrets.token_urlsafe(32)
    provision(database_engine, tenant, role, password)
    with session_scope(database_engine) as session:
        session.add(Tenant(id=other, name="Fictional other company"))
        session.flush()
        session.add_all([CacheEntry(tenant_id=tenant, question="Fictional own question", answer="Own answer"),
                         CacheEntry(tenant_id=other, question="Fictional other question", answer="Other answer")])
    url = database_engine.url
    settings = DatabaseSettings(host=url.host, port=url.port, name=url.database, user=role, password=password)
    engine = create_database_engine(settings)
    try:
        yield engine, tenant, other, settings
    finally:
        engine.dispose()
        with database_engine.begin() as connection:
            connection.execute(delete(PublicDemoBucket).where(PublicDemoBucket.tenant_id.in_([tenant, other])))
            connection.execute(delete(CacheEntry).where(CacheEntry.tenant_id.in_([tenant, other])))
            connection.execute(delete(RuntimeIdentity).where(RuntimeIdentity.role_name == role))
            connection.execute(delete(Tenant).where(Tenant.id.in_([tenant, other])))
            with connection.connection.driver_connection.cursor() as cursor:
                cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                cursor.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_raw_sql_cannot_read_without_context_or_cross_tenant_even_if_context_is_changed(runtime):
    engine, tenant, other, _ = runtime
    with engine.connect() as connection:
        check_runtime(connection)
    with session_scope(engine) as session:
        assert session.execute(text("SELECT * FROM cache_entries")).all() == []
    with session_scope(engine, tenant) as session:
        assert session.execute(text("SELECT question FROM cache_entries")).scalars().all() == ["Fictional own question"]
        assert session.execute(text("SELECT id FROM tenants")).scalars().all() == [tenant]
        assert session.execute(text("SELECT tenant_id FROM runtime_identities")).scalars().all() == [tenant]
        set_tenant(session, other)
        assert session.execute(text("SELECT * FROM cache_entries")).all() == []
        assert session.execute(text("SELECT * FROM tenants")).all() == []


def test_cross_tenant_insert_update_delete_are_blocked(runtime):
    engine, tenant, other, _ = runtime
    with pytest.raises(DBAPIError):
        with session_scope(engine, tenant) as session:
            session.execute(text("INSERT INTO cache_entries (id,tenant_id,question,answer) VALUES (:id,:tenant,'fake','fake')"),
                            {"id": uuid4(), "tenant": other})
    with session_scope(engine, tenant) as session:
        assert session.execute(text("UPDATE cache_entries SET answer='tampered' WHERE tenant_id=:other"), {"other": other}).rowcount == 0
        assert session.execute(text("DELETE FROM cache_entries WHERE tenant_id=:other"), {"other": other}).rowcount == 0
    with pytest.raises(DBAPIError):
        with session_scope(engine, tenant) as session:
            session.execute(text("UPDATE cache_entries SET tenant_id=:other"), {"other": other})


@pytest.mark.parametrize("statement", ["TRUNCATE cache_entries", "ALTER TABLE cache_entries DISABLE ROW LEVEL SECURITY",
    "DELETE FROM runtime_identities", "UPDATE tenants SET name='tampered'", "CREATE TABLE public.forbidden(id int)"])
def test_runtime_has_no_admin_privileges(runtime, statement):
    with pytest.raises(DBAPIError):
        with session_scope(runtime[0], runtime[1]) as session:
            session.execute(text(statement))


def test_context_is_transaction_local_and_bootstrap_role_is_rejected(runtime, database_engine):
    engine, tenant, _, _ = runtime
    with session_scope(engine, tenant) as session:
        assert session.scalar(select(CacheEntry.id)) is not None
    with session_scope(engine) as session:
        assert session.scalar(select(CacheEntry.id)) is None
    with database_engine.connect() as connection:
        with pytest.raises(SQLAlchemyError):
            check_runtime(connection)


def test_full_authenticated_offline_flow_with_real_runtime_role(runtime, monkeypatch):
    engine, tenant, _, settings = runtime
    app.dependency_overrides.pop(authorize, None)
    reset_limiter()
    key = secrets.token_urlsafe(32)
    for name, value in {"APP_MODE": "demo", "SMARTCACHE_API_KEY": key, "DB_HOST": settings.host,
                        "DB_PORT": str(settings.port), "DB_NAME": settings.name, "DB_USER": settings.user,
                        "DB_PASSWORD": settings.password.get_secret_value(), "CACHE_TENANT_ID": str(tenant)}.items():
        monkeypatch.setenv(name, value)
    with TestClient(app, headers={"Authorization": f"Bearer {key}"}) as client:
        assert client.get("/ready").json() == {"status": "ready", "mode": "demo", "hosting": "local"}
        responses = [client.post("/ask", json={"question": question}) for question in (
            "How do I return unworn shoes?", "How do I return unworn shoes?",
            "What is the process for returning shoes I have not worn?")]
        assert [response.status_code for response in responses] == [200, 200, 200]
        assert [response.json()["cache_status"] for response in responses] == ["miss", "exact_hit", "semantic_hit"]
        assert all(response.json()["model"] == "offline-demo" for response in responses)
        assert len({response.json()["answer"] for response in responses}) == 1
        assert client.get("/status").status_code == 200
    with session_scope(engine, tenant) as session:
        entry = session.scalar(select(CacheEntry).where(CacheEntry.exact_key.is_not(None)))
        assert entry.embedding_version == "offline-demo-v1"
    assert prune(engine, tenant, invalidate=True) >= 1


def test_prune_is_expiry_and_tenant_scoped(runtime, database_engine):
    engine, tenant, other, _ = runtime
    with session_scope(database_engine) as session:
        for owner in (tenant, other):
            session.add(CacheEntry(tenant_id=owner, question="Expired fictional", answer="Fictional",
                                   exact_key=uuid4().hex, expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)))
    assert prune(engine, tenant) == 1
    with session_scope(database_engine) as session:
        assert session.scalar(select(CacheEntry.id).where(CacheEntry.tenant_id == other, CacheEntry.exact_key.is_not(None)))


def test_provision_is_repeatable_and_cannot_rebind_role(runtime, database_engine):
    engine, tenant, other, settings = runtime
    provision(database_engine, tenant, settings.user, settings.password.get_secret_value())
    with pytest.raises(ValueError, match="Refusing"):
        provision(database_engine, other, settings.user, settings.password.get_secret_value())
    with session_scope(engine, tenant) as session:
        assert session.scalar(select(RuntimeIdentity.tenant_id)) == tenant


def test_demo_vectors_cannot_be_reused_in_live_mode(monkeypatch):
    import asyncio
    from app.demo import DemoEmbeddingProvider
    from app.embeddings import embedding_is_current
    monkeypatch.setenv("APP_MODE", "demo")
    vector = asyncio.run(DemoEmbeddingProvider().embed("How do I reset my password?"))
    assert embedding_is_current(vector)
    monkeypatch.setenv("APP_MODE", "live")
    assert not embedding_is_current(vector)


def test_concurrent_admissions_obey_tenant_capacity(runtime, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from app.exact_cache import ExactCache, prepare_scope
    from app.faq_policy import REVIEWED_PARAPHRASES
    engine, tenant, _, _ = runtime
    monkeypatch.setenv("APP_MODE", "demo")
    monkeypatch.setenv("CACHE_TENANT_ID", str(tenant))
    monkeypatch.setenv("CACHE_MAX_ENTRIES", "3")
    questions = ["How do I return unworn shoes?", "Can I return shoes worn outside?",
                 "How do I reset my password?", *REVIEWED_PARAPHRASES]
    scopes = [prepare_scope(question)[0] for question in questions]
    store = ExactCache(lambda: engine)
    def save(scope):
        store.save(scope, scope.approved_answer)
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(save, scopes))
    with session_scope(engine, tenant) as session:
        entries = list(session.scalars(select(CacheEntry)))
        assert len(entries) == 3
        assert all(prepare_scope(entry.question)[0].admits(entry.answer) for entry in entries)


def test_demo_and_live_exact_identity_differ_even_with_same_model_name(monkeypatch):
    from app.exact_cache import prepare_scope
    monkeypatch.setenv("CACHE_TENANT_ID", str(uuid4()))
    monkeypatch.setenv("APP_MODE", "demo")
    demo, _ = prepare_scope("How do I reset my password?")
    monkeypatch.setenv("APP_MODE", "live")
    monkeypatch.setenv("OPENAI_MODEL", "offline-demo")
    live, _ = prepare_scope(demo.question)
    assert live.model == demo.model
    assert live.exact_key != demo.exact_key
    assert live.context_key != demo.context_key


def test_public_budget_is_bound_to_restricted_login_tenant(runtime, monkeypatch):
    from app.public_demo import reserve
    from app.config import PublicDemoSettings
    engine, tenant, other, _ = runtime
    monkeypatch.setattr("app.public_demo.runtime_engine",lambda:engine)
    reserve(tenant,PublicDemoSettings(enabled=True),generation=True)
    with session_scope(engine,tenant) as session:
        assert len(session.execute(text("SELECT * FROM public_demo_buckets")).all()) == 2
    with session_scope(engine,other) as session:
        assert session.execute(text("SELECT * FROM public_demo_buckets")).all() == []
    with pytest.raises(DBAPIError):
        reserve(other,PublicDemoSettings(enabled=True),generation=True)


def test_public_isolation_page_checks_live_rls_without_exposing_identity_or_secrets(runtime, monkeypatch):
    engine, tenant, other, settings = runtime
    for name,value in {"APP_MODE":"demo","PUBLIC_DEMO_ENABLED":"true","CACHE_TENANT_ID":str(tenant)}.items():
        monkeypatch.setenv(name,value)
    monkeypatch.setattr("app.public_demo.runtime_engine",lambda:engine)
    with TestClient(app) as client:
        response = client.get("/demo/isolation")
    assert response.status_code == 200
    data = response.json()
    assert all(data["checks"].values()) and len(data["checks"]) == 4
    assert data["provider_calls"] == 0 and data["protected_tables"] == 4
    assert data["verification"] == "Live read-only PostgreSQL checks"
    for private_value in (str(tenant),str(other),settings.user,settings.password.get_secret_value()):
        assert private_value not in response.text
    # Wrong-context verification must not leak into a later transaction.
    with session_scope(engine,tenant) as session:
        assert session.scalar(select(Tenant.id)) == tenant


def test_isolation_check_rejects_another_company_configuration(runtime):
    from app.tenant_isolation import inspect_isolation
    engine,_,other,_ = runtime
    with pytest.raises(SQLAlchemyError,match="binding"):
        inspect_isolation(engine,other)


def test_runtime_rejects_missing_quota_table_row_security(runtime, database_engine):
    engine,_,_,_ = runtime
    try:
        with database_engine.begin() as connection:
            connection.execute(text("ALTER TABLE public_demo_buckets DISABLE ROW LEVEL SECURITY"))
        with engine.connect() as connection:
            with pytest.raises(SQLAlchemyError,match="Restricted"):
                check_runtime(connection)
    finally:
        with database_engine.begin() as connection:
            connection.execute(text("ALTER TABLE public_demo_buckets ENABLE ROW LEVEL SECURITY"))


def test_two_company_logins_get_different_answers_for_the_same_question(runtime, database_engine):
    engine_a,tenant_a,tenant_b,settings = runtime
    role_b,password_b = "sc_"+uuid4().hex,secrets.token_urlsafe(32)
    engine_b = None
    try:
        provision(database_engine,tenant_b,role_b,password_b)
        engine_b = create_database_engine(settings.model_copy(update={"user":role_b,"password":type(settings.password)(password_b)}))
        with session_scope(database_engine) as session:
            session.add_all([CacheEntry(tenant_id=tenant_a,question="What is your return policy?",answer="Unworn shoes: 30 days."),
                             CacheEntry(tenant_id=tenant_b,question="What is your return policy?",answer="Unworn shoes: 14 days.")])
        for own_engine,own_tenant,other_tenant,expected in [(engine_a,tenant_a,tenant_b,"Unworn shoes: 30 days."),
                                                          (engine_b,tenant_b,tenant_a,"Unworn shoes: 14 days.")]:
            with session_scope(own_engine,own_tenant) as session:
                # Deliberately omit a tenant WHERE clause: PostgreSQL enforces it.
                assert session.execute(text("SELECT answer FROM cache_entries WHERE question='What is your return policy?'")).scalars().all() == [expected]
                assert session.scalar(select(CacheEntry.id).where(CacheEntry.tenant_id==other_tenant)) is None
                assert session.execute(text("UPDATE cache_entries SET answer='tampered' WHERE tenant_id=:other"),{"other":other_tenant}).rowcount == 0
                assert session.execute(text("DELETE FROM cache_entries WHERE tenant_id=:other"),{"other":other_tenant}).rowcount == 0
                set_tenant(session,other_tenant)
                assert session.execute(text("SELECT answer FROM cache_entries")).all() == []
    finally:
        if engine_b is not None:
            engine_b.dispose()
        with database_engine.begin() as connection:
            connection.execute(delete(RuntimeIdentity).where(RuntimeIdentity.role_name==role_b))
            with connection.connection.driver_connection.cursor() as cursor:
                cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role_b)))
                cursor.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role_b)))


@pytest.fixture
def comparison_pair(runtime,database_engine,monkeypatch):
    engine_a,tenant_a,tenant_b,settings = runtime
    role_b,password_b = "sc_"+uuid4().hex,secrets.token_urlsafe(32)
    engine_b = None
    provisioned = False
    try:
        provision(database_engine,tenant_b,role_b,password_b)
        provisioned = True
        engine_b = create_database_engine(settings.model_copy(update={"user":role_b,"password":type(settings.password)(password_b)}))
        for name,value in {"APP_MODE":"demo","PUBLIC_DEMO_ENABLED":"true","CACHE_TENANT_ID":str(tenant_a),
                           "DB_HOST":settings.host,"DB_PORT":str(settings.port),"DB_NAME":settings.name,
                           "DB_USER":settings.user,"DB_PASSWORD":settings.password.get_secret_value(),
                           "ISOLATION_DEMO_ENABLED":"true","ISOLATION_DEMO_TENANT_ID":str(tenant_b),
                           "ISOLATION_DEMO_DB_USER":role_b,"ISOLATION_DEMO_DB_PASSWORD":password_b}.items():
            monkeypatch.setenv(name,value)
        monkeypatch.setattr("app.public_demo.runtime_engine",lambda:engine_a)
        yield engine_a,tenant_a,engine_b,tenant_b,settings,role_b,password_b
    finally:
        if engine_b is not None:
            engine_b.dispose()
        if provisioned:
            with database_engine.begin() as connection:
                connection.execute(delete(RuntimeIdentity).where(RuntimeIdentity.role_name==role_b))
                with connection.connection.driver_connection.cursor() as cursor:
                    cursor.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role_b)))
                    cursor.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role_b)))


def test_live_comparison_loads_two_owned_rows_and_reuses_without_merging(comparison_pair,database_engine):
    from app.company_comparison import compare_companies,EXACT_KEY,SAMPLES
    engine_a,tenant_a,engine_b,tenant_b,_,_,_ = comparison_pair
    first = compare_companies(engine_a,tenant_a,engine_b,tenant_b)
    second = compare_companies(engine_a,tenant_a,engine_b,tenant_b)
    assert [item["cache_status"] for item in first["companies"]] == ["sample_loaded","sample_loaded"]
    assert [item["cache_status"] for item in second["companies"]] == ["exact_hit","exact_hit"]
    assert all(second["checks"].values()) and second["provider_calls"] == 0 and second["shared_cache"] is False
    assert [item["return_window_days"] for item in second["companies"]] == [30,14]
    with session_scope(database_engine) as session:
        rows = list(session.scalars(select(CacheEntry).where(CacheEntry.exact_key==EXACT_KEY)))
        assert len(rows)==2 and {row.tenant_id for row in rows} == {tenant_a,tenant_b}
        assert {row.answer for row in rows} == {item["answer"] for item in SAMPLES}
        assert all(row.total_tokens is None for row in rows)


def test_comparison_endpoint_exposes_only_approved_public_samples(comparison_pair):
    _,tenant_a,_,tenant_b,settings,role_b,password_b = comparison_pair
    with TestClient(app) as client:
        response = client.post("/demo/isolation/compare",json={})
    assert response.status_code==200 and all(response.json()["checks"].values())
    for secret in (str(tenant_a),str(tenant_b),settings.user,settings.password.get_secret_value(),role_b,password_b):
        assert secret not in response.text


@pytest.mark.parametrize("payload", [{"tenant_id":str(uuid4())},{"company":"private-customer"},{"question":"My private account is 12345"},{"password":"forged"}])
def test_comparison_endpoint_rejects_identity_and_data_overrides(comparison_pair,payload):
    with TestClient(app) as client:
        assert client.post("/demo/isolation/compare",json=payload).status_code==422


def test_comparison_rejects_a_wrong_secondary_tenant_binding(comparison_pair,monkeypatch):
    monkeypatch.setenv("ISOLATION_DEMO_TENANT_ID",str(uuid4()))
    with TestClient(app) as client:
        response=client.post("/demo/isolation/compare",json={})
    assert response.status_code==503 and "companies" not in response.json()


def test_comparison_cannot_claim_success_when_cross_company_probe_fails(comparison_pair,monkeypatch):
    monkeypatch.setattr("app.company_comparison.verify_foreign_reads",lambda *args:(False,True))
    with TestClient(app) as client:
        response=client.post("/demo/isolation/compare",json={})
    assert response.status_code==503 and "checks" not in response.json()


def test_comparison_rejects_identical_company_ids(comparison_pair):
    from app.company_comparison import compare_companies
    engine_a,tenant_a,engine_b,_,_,_,_=comparison_pair
    with pytest.raises(SQLAlchemyError,match="separate company"):
        compare_companies(engine_a,tenant_a,engine_b,tenant_a)


def test_comparison_preserves_main_chat_cache_and_replaces_invalid_sample(comparison_pair,database_engine):
    from app.company_comparison import compare_companies,EXACT_KEY
    from app.exact_cache import ExactCache,prepare_scope
    engine_a,tenant_a,engine_b,tenant_b,_,_,_=comparison_pair
    scope,_=prepare_scope("How do I return unworn shoes?")
    main_cache=ExactCache(lambda:engine_a)
    main_cache.save(scope,scope.approved_answer)
    compare_companies(engine_a,tenant_a,engine_b,tenant_b)
    with database_engine.begin() as connection:
        connection.execute(text("UPDATE cache_entries SET answer='Unapproved 999-day policy' WHERE tenant_id=:tenant AND exact_key=:key"),{"tenant":tenant_b,"key":EXACT_KEY})
    fixed=compare_companies(engine_a,tenant_a,engine_b,tenant_b)
    assert fixed["companies"][1]["cache_status"]=="sample_loaded"
    assert "14 days" in fixed["companies"][1]["answer"]
    assert main_cache.lookup(scope)==scope.approved_answer


def test_single_public_company_policies_bypass_cache(comparison_pair,database_engine):
    from app.company_comparison import EXACT_KEY,QUESTION
    with TestClient(app) as client:
        harbor=client.post("/demo/company/ask",json={"company":"harbor","question":QUESTION})
        assert harbor.status_code==200 and "14 days" in harbor.json()["answer"]
        assert harbor.json()["response_origin"]=="policy" and harbor.json()["llm_calls"]==0
        assert harbor.json()["cache_status"]=="bypass"
        assert harbor.json()["llm_calls_saved"]==harbor.json()["estimated_tokens_saved"]==0
        with session_scope(database_engine) as session:
            assert list(session.scalars(select(CacheEntry.tenant_id).where(CacheEntry.exact_key==EXACT_KEY)))==[]
        northstar=client.post("/demo/company/ask",json={"company":"northstar","question":QUESTION})
        assert "30 days" in northstar.json()["answer"]
        assert client.get("/demo/config").json()["company_samples_enabled"] is True


@pytest.mark.parametrize("payload", [
    {"company":"private-customer","question":"What is your return policy?"},
    {"company":str(uuid4()),"question":"What is your return policy?"},
    {"company":"harbor","question":"What is your return policy?","tenant_id":str(uuid4())},
])
def test_company_sample_rejects_private_or_arbitrary_tenant_selection(comparison_pair,payload):
    with TestClient(app) as client:
        assert client.post("/demo/company/ask",json=payload).status_code==422


def test_company_sample_unknown_or_personal_text_never_reaches_database(comparison_pair,monkeypatch):
    from unittest.mock import Mock
    blocked=Mock(side_effect=AssertionError("Personal sample question reached the database"))
    monkeypatch.setattr("app.public_demo.runtime_engine",blocked)
    with TestClient(app) as client:
        response=client.post("/demo/company/ask",json={"company":"harbor","question":"My account number is 12345"})
    assert response.status_code==200 and response.json()["response_origin"]=="policy"
    assert response.json()["llm_calls"]==0
    blocked.assert_not_called()


def test_company_sample_wrong_binding_fails_without_returning_another_company_answer(comparison_pair,monkeypatch):
    monkeypatch.setenv("ISOLATION_DEMO_TENANT_ID",str(uuid4()))
    with TestClient(app) as client:
        response=client.post("/demo/isolation/compare",json={})
    assert response.status_code==503 and "answer" not in response.json()

def test_commerce_cache_exact_semantic_and_tenant_boundaries(comparison_pair):
    from types import SimpleNamespace
    from app.commerce_support import CommerceCache, make_scope
    first,tenant_a,second,tenant_b,_,_,_=comparison_pair
    p=SimpleNamespace(generation_provider="groq",generation_model="test",generation_max_output_tokens=512)
    q="I received the wrong shoe size. What should I do?"
    paraphrase="The incorrect size arrived. Can I exchange it?"
    a=make_scope("northstar",tenant_a,q,"wrong_size",p,3600)
    b=make_scope("harbor",tenant_b,q,"wrong_size",p,3600)
    ca,cb=CommerceCache(lambda:first),CommerceCache(lambda:second)
    ca.save(a,"\n\n".join(a.facts),usage={"input_tokens":100,"output_tokens":20,"total_tokens":120})
    assert ca.find(a)[0]=="exact_hit"
    assert ca.find(make_scope("northstar",tenant_a,paraphrase,"wrong_size",p,3600))[0]=="semantic_hit"
    assert cb.find(b) is None
    cb.save(b,"\n\n".join(b.facts),usage={"input_tokens":100,"output_tokens":20,"total_tokens":120})
    assert "14 days" in cb.find(b)[1] and "30 days" in ca.find(a)[1]
    assert ca.find(make_scope("northstar",tenant_a,"My shoes arrived damaged","damaged",p,3600)) is None

def test_commerce_cache_expiration_policy_version_and_concurrent_tenants(comparison_pair,database_engine,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone
    from app.commerce_support import CommerceCache, make_scope, facts_for, COMPANIES
    first,tenant_a,second,tenant_b,_,_,_=comparison_pair
    p=SimpleNamespace(generation_provider="groq",generation_model="test",generation_max_output_tokens=512)
    q="I received the wrong shoe size. What should I do?"
    a=make_scope("northstar",tenant_a,q,"wrong_size",p,3600)
    b=make_scope("harbor",tenant_b,q,"wrong_size",p,3600)
    ca,cb=CommerceCache(lambda:first),CommerceCache(lambda:second)
    # Concurrent writes use distinct restricted roles and tenants.
    with ThreadPoolExecutor(max_workers=2) as pool:
        writes=[pool.submit(cache.save,scope,"\n\n".join(scope.facts)) for cache,scope in [(ca,a),(cb,b)]]
        for f in writes: f.result()
    def read(i):
        cache,scope,days=(ca,a,30) if i%2==0 else (cb,b,14)
        status,answer,_=cache.find(scope)
        return status=="exact_hit" and f"{days} days" in answer
    # Read bursts execute against PostgreSQL; no provider calls.
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(read,range(200)))
    changed_model=SimpleNamespace(**{**vars(p),"generation_model":"changed"})
    assert ca.find(make_scope("northstar",tenant_a,q,"wrong_size",changed_model,3600)) is None
    monkeypatch.setitem(COMPANIES["northstar"],"days",21)
    changed=make_scope("northstar",tenant_a,q,"wrong_size",p,3600)
    assert ca.find(changed) is None
    monkeypatch.setitem(COMPANIES["northstar"],"days",30)
    with database_engine.begin() as conn:
        conn.execute(text("UPDATE cache_entries SET expires_at=:expired WHERE tenant_id=:tenant AND exact_key=:key"),
            {"expired":datetime.now(timezone.utc)-timedelta(seconds=1),"tenant":tenant_a,"key":a.exact_key})
    assert ca.find(a) is None and cb.find(b)[0]=="exact_hit"


def test_pooled_commerce_coordinator_burst_isolated_postgres(comparison_pair, monkeypatch):
    """Exercise real coordinator, durable quota, pooled roles and exact/semantic reads.
    No production traffic and no provider calls. A quota rejection must fall back."""
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.commerce_support import CommerceCache, make_scope
    from app.database import close_public_pools, public_pool
    from app.config import load_database_settings, load_company_comparison_settings, load_settings
    from app.public_demo import reserve
    from app.config import PublicDemoSettings
    from time import perf_counter
    from app.commerce_support import answer_support
    import asyncio
    first,tenant_a,second,tenant_b,_,_,_=comparison_pair
    monkeypatch.setenv("APP_MODE","live")
    monkeypatch.setenv("LLM_PROVIDER","groq")
    monkeypatch.setenv("GROQ_MODEL","test-model")
    monkeypatch.setenv("GROQ_API_KEY","fictional-key")
    database=load_database_settings()
    comparison=load_company_comparison_settings()
    other=database.model_copy(update={"user":comparison.user,"password":comparison.password})
    # Local fixtures use the same pool code without pretending local PostgreSQL is hosted.
    p=load_settings()
    q="How do I cancel my order?"
    qa="How can I cancel my order?"
    settings=PublicDemoSettings(enabled=True,requests_per_minute=120)
    primary=lambda:public_pool(database,"northstar")
    secondary=lambda:public_pool(other,"harbor")
    no_generation=Mock(side_effect=AssertionError("Warm workload tried generation"))
    try:
        for company,tenant,factory in [("northstar",tenant_a,primary),("harbor",tenant_b,secondary)]:
            scope=make_scope(company,tenant,q,"cancel",p,3600)
            CommerceCache(factory,pooled=True).save(scope,"\n\n".join(scope.facts),usage={"input_tokens":10,"output_tokens":2,"total_tokens":12})
        # 100 real route-coordinator requests in an isolated database. The durable
        # request counter is not bypassed, and no private or real customer data is used.
        def request(i):
            company,tenant,factory,days=("northstar",tenant_a,primary,30) if i%2==0 else ("harbor",tenant_b,secondary,14)
            question=q if i%4<2 else qa
            r=asyncio.run(answer_support(company,question,tenant,p,factory,
                lambda:reserve(tenant_a,settings,engine=primary()),no_generation,perf_counter(),pooled=True))
            assert r.cache_status==("exact_hit" if question==q else "semantic_hit")
            assert f"{days} days" in r.answer and r.llm_calls==0
            return r.elapsed_ms
        with ThreadPoolExecutor(max_workers=8) as pool:
            timings=list(pool.map(request,range(100)))
        assert len(timings)==100
        no_generation.assert_not_called()
        for factory,foreign in [(primary,tenant_b),(secondary,tenant_a)]:
            with session_scope(factory()) as s:
                assert s.scalar(select(CacheEntry.id)) is None
                set_tenant(s,foreign)
                assert s.scalar(select(CacheEntry.id)) is None
        print(f"100 pooled commerce requests passed; p50={sorted(timings)[49]:.2f}ms p95={sorted(timings)[94]:.2f}ms")
    finally:
        close_public_pools()
