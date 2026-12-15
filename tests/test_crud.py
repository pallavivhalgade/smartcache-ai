"""Fictional records in an isolated, real PostgreSQL database."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app import crud
from app.models import CacheEntry, Tenant


def test_tenant_lifecycle(database_session):
    session = database_session
    tenant = crud.create_tenant(session, "Northstar Gear — fictional")
    assert isinstance(tenant.id, UUID)
    assert tenant.created_at.tzinfo is not None
    assert crud.get_tenant(session, tenant.id) is tenant
    assert crud.list_tenants(session) == [tenant]
    assert crud.rename_tenant(session, tenant.id, "Fictional Northstar Updated").name == "Fictional Northstar Updated"
    assert crud.delete_tenant(session, tenant.id)
    assert crud.get_tenant(session, tenant.id) is None
    assert not crud.delete_tenant(session, tenant.id)
    assert crud.rename_tenant(session, uuid4(), "Fictional Missing") is None


def test_entry_lifecycle_and_relationship(database_session):
    session = database_session
    tenant = crud.create_tenant(session, "Fictional Northstar")
    entry = crud.create_cache_entry(session, tenant.id, "How do I return unworn shoes?", "Within 30 days.")
    assert isinstance(entry.id, UUID)
    assert entry.tenant is tenant
    assert entry in tenant.entries
    assert entry.embedding is None
    assert entry.created_at.tzinfo is not None
    assert entry.updated_at.tzinfo is not None
    assert crud.get_cache_entry(session, tenant.id, entry.id) is entry
    assert crud.list_cache_entries(session, tenant.id) == [entry]
    changed = crud.update_cache_entry(session, tenant.id, entry.id, question="Fictional revised question?", answer="Revised fictional answer.")
    assert changed.answer == "Revised fictional answer."
    assert changed.tenant_id == tenant.id
    assert crud.delete_cache_entry(session, tenant.id, entry.id)
    assert crud.get_cache_entry(session, tenant.id, entry.id) is None
    assert not crud.delete_cache_entry(session, tenant.id, entry.id)


def test_other_tenant_cannot_read_update_or_delete_entry(database_session):
    session = database_session
    owner = crud.create_tenant(session, "Fictional Northstar")
    other = crud.create_tenant(session, "Fictional Lakeside")
    entry = crud.create_cache_entry(session, owner.id, "A public question?", "A fictional answer.")
    assert crud.get_cache_entry(session, other.id, entry.id) is None
    assert crud.list_cache_entries(session, other.id) == []
    assert crud.update_cache_entry(session, other.id, entry.id, question="Wrong owner?", answer="Must not change") is None
    assert not crud.delete_cache_entry(session, other.id, entry.id)
    session.refresh(entry)
    assert entry.answer == "A fictional answer."


@pytest.mark.parametrize("tenant_id", [None, uuid4()], ids=["missing-owner", "nonexistent-owner"])
def test_database_enforces_owner_even_when_crud_is_bypassed(database_session, tenant_id):
    session = database_session
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(CacheEntry(tenant_id=tenant_id, question="Fictional question?", answer="Fictional answer."))
            session.flush()


def test_tenant_with_entries_cannot_be_deleted(database_session):
    session = database_session
    tenant = crud.create_tenant(session, "Fictional Protected Company")
    entry = crud.create_cache_entry(session, tenant.id, "Fictional question?", "Fictional answer.")
    # Load the relationship too: ORM must not null out the required foreign key.
    assert tenant.entries == [entry]
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            crud.delete_tenant(session, tenant.id)
    assert crud.get_cache_entry(session, tenant.id, entry.id) is not None
    assert crud.delete_cache_entry(session, tenant.id, entry.id)
    assert crud.delete_tenant(session, tenant.id)


@pytest.mark.parametrize("field", ["question", "answer"])
def test_database_rejects_blank_entry_text(database_session, field):
    session = database_session
    tenant = crud.create_tenant(session, "Fictional Validation Company")
    values = {"question": "Question?", "answer": "Answer."}
    values[field] = "   "
    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(CacheEntry(tenant_id=tenant.id, **values))
            session.flush()


def test_pagination_and_invalid_text(database_session):
    session = database_session
    tenant = crud.create_tenant(session, "Fictional Pagination Company")
    for number in range(3):
        crud.create_cache_entry(session, tenant.id, f"Fictional question {number}?", "Fictional answer.")
    first = crud.list_cache_entries(session, tenant.id, limit=1)
    second = crud.list_cache_entries(session, tenant.id, limit=1, offset=1)
    assert len(first) == len(second) == 1
    assert first[0].id != second[0].id
    with pytest.raises(ValueError):
        crud.list_cache_entries(session, tenant.id, limit=0)
    with pytest.raises(ValueError):
        crud.create_tenant(session, "  ")
    with pytest.raises(ValueError):
        crud.create_cache_entry(session, tenant.id, "x" * 2001, "Fictional answer.")
