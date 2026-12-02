from __future__ import annotations

from conftest import person

from gtm_integrations.attio_sync import sync


def test_operator_edit_locks_field_and_extraction_respects_it(env):
    sync.apply_extraction(env.store, "t1", "r1", {"relationship_type": "prospect"})
    changes = sync.sync_from_crm(env.store, "t1", person("r1", relationship_type=["client"]))
    assert changes == ["relationship_type_locked=on"]
    skipped = sync.apply_extraction(env.store, "t1", "r1",
                                    {"relationship_type": "vendor", "narrative": "new text"})
    row = env.store.contact("t1", "r1")
    assert skipped == ["relationship_type"]
    assert row["relationship_type"] == "client" and row["narrative"] == "new text"


def test_clearing_the_crm_field_releases_the_lock(env):
    sync.sync_from_crm(env.store, "t1", person("r1", source=["referral"]))
    assert sync.sync_from_crm(env.store, "t1", person("r1", source=[])) == ["source_locked=off"]
    sync.apply_extraction(env.store, "t1", "r1", {"source": "event"})
    assert env.store.contact("t1", "r1")["source"] == "event"


def test_our_own_ai_value_read_back_from_crm_does_not_lock(env):
    sync.apply_extraction(env.store, "t1", "r1", {"relationship_type": "prospect"})
    sync.sync_from_crm(env.store, "t1", person("r1", relationship_type=["prospect"]))
    assert env.store.contact("t1", "r1")["relationship_type_locked"] == 0


def test_operator_fields_always_follow_the_crm(env):
    sync.sync_from_crm(env.store, "t1", person("r1", name="Old Name"))
    sync.sync_from_crm(env.store, "t1", person("r1", name="New Name", do_not_contact=True))
    row = env.store.contact("t1", "r1")
    assert row["full_name"] == "New Name" and row["do_not_contact"] == 1


def test_extraction_cannot_write_operator_fields(env):
    sync.sync_from_crm(env.store, "t1", person("r1", name="Real Name"))
    sync.apply_extraction(env.store, "t1", "r1", {"full_name": "Guessed Name"})
    assert env.store.contact("t1", "r1")["full_name"] == "Real Name"
