from __future__ import annotations

from conftest import TOKEN, evt, person

from gtm_integrations.attio_sync import worker


def test_only_one_claimer_wins_a_job(env):
    env.deliver(evt("record.created", "r1"))
    job_id = env.store.oldest_queued_ids()[0]
    assert env.store.try_claim(job_id) is True
    assert env.store.try_claim(job_id) is False  # a second worker read the same id
    assert worker.claim_one(env.store) is None


def test_claim_takes_oldest_first(env):
    env.deliver(evt("record.created", "r1"))
    env.clock.advance(1)
    env.deliver(evt("record.created", "r2"))
    assert worker.claim_one(env.store).payload["record_id"] == "r1"
    assert worker.claim_one(env.store).payload["record_id"] == "r2"


def test_created_adds_contact_extracts_and_marks_tracked_in_crm(env):
    env.crm.put_person(TOKEN, person("r1"))
    env.deliver(evt("record.created", "r1"))
    [result] = worker.drain(env.deps)
    assert result["status"] == "complete"
    row = env.store.contact("t1", "r1")
    assert row["work_email"] == "r1@example.com" and row["narrative"]
    assert env.crm.records[TOKEN]["r1"]["tracking"] is True


def test_non_person_record_is_skipped_cleanly(env):
    env.crm.put_person(TOKEN, {"object": "companies", "record_id": "c1"})
    env.deliver(evt("record.created", "c1"))
    assert worker.drain(env.deps)[0]["note"] == "skipped: not a person record"
    assert env.store.contact("t1", "c1") is None


def test_delete_is_soft(env):
    env.crm.put_person(TOKEN, person("r1"))
    env.deliver(evt("record.created", "r1"))
    worker.drain(env.deps)
    env.deliver(evt("record.deleted", "r1"))
    worker.drain(env.deps)
    row = env.store.contact("t1", "r1")
    assert row is not None and row["tracked"] == 0 and row["deleted_in_crm_at"]


def test_merge_soft_deletes_duplicate_and_resyncs_survivor(env):
    env.crm.put_person(TOKEN, person("keep"))
    env.crm.put_person(TOKEN, person("dup"))
    env.deliver(evt("record.created", "keep"), evt("record.created", "dup"))
    worker.drain(env.deps)
    env.crm.records[TOKEN]["keep"]["name"] = "Pat Merged"
    env.clock.advance(1000)
    env.deliver(evt("record.merged", "dup", merged_into_record_id="keep"))
    worker.drain(env.deps)
    assert env.store.contact("t1", "dup")["tracked"] == 0
    assert env.store.contact("t1", "keep")["full_name"] == "Pat Merged"


def test_failed_job_alerts_and_is_never_retried_automatically(env):
    env.crm.put_person(TOKEN, person("r1"))
    env.crm.fail_patches.add("r1")
    env.deliver(evt("record.created", "r1"))
    [result] = worker.drain(env.deps)
    assert result["status"] == "failed"
    assert len(env.alerter.sent) == 1 and "failed" in env.alerter.sent[0]["subject"]
    assert worker.drain(env.deps) == []  # stays failed
    assert env.store.job_counts() == {"failed": 1}
    env.crm.fail_patches.clear()
    env.store.requeue(result["job"])  # a human decides
    assert worker.drain(env.deps)[0]["status"] == "complete"


def test_update_right_after_our_own_write_is_treated_as_echo(env):
    env.crm.put_person(TOKEN, person("r1"))
    env.deliver(evt("record.created", "r1"))
    worker.drain(env.deps)
    env.deliver(evt("record.updated", "r1"))
    assert worker.drain(env.deps)[0]["note"].startswith("skipped: echo")
    env.clock.advance(worker.SELF_WRITE_ECHO_S + 1)
    env.deliver(evt("record.updated", "r1"))
    assert worker.drain(env.deps)[0]["note"].startswith("updated")

