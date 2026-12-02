from __future__ import annotations

import os
import urllib.parse

import pytest
from conftest import TOKEN, WS, person

from gtm_integrations.attio_sync import actions, oauth, sync
from gtm_integrations.attio_sync.crm import TokenGrant
from gtm_integrations.attio_sync.providers import MockProspeoFinder, TemplateDrafter

CFG = oauth.InstallConfig("https://crm.example.com/authorize", "cid",
                          "https://api.example.com/oauth/callback")


def _state(link):
    return urllib.parse.parse_qs(urllib.parse.urlparse(link).query)["state"][0]


def test_state_nonce_is_single_use_and_expires(env):
    env.store.add_tenant("t2", "Tenant Two")
    env.crm.add_install("c1", TokenGrant("tok-2", "ws-2"))
    state = _state(oauth.start_install(env.store, "t2", CFG))
    assert oauth.handle_callback(env.store, env.crm, env.cipher, code="c1", state=state) == "t2"
    with pytest.raises(oauth.OAuthError, match="invalid_state"):
        oauth.handle_callback(env.store, env.crm, env.cipher, code="c1", state=state)
    old = _state(oauth.start_install(env.store, "t2", CFG))
    env.clock.advance(oauth.STATE_MAX_AGE_S + 1)
    with pytest.raises(oauth.OAuthError, match="invalid_state"):
        oauth.handle_callback(env.store, env.crm, env.cipher, code="c1", state=old)


def test_workspace_cannot_move_to_another_tenant(env):
    env.store.add_tenant("t2", "Tenant Two")
    env.crm.add_install("c2", TokenGrant("tok-x", WS))  # WS already belongs to t1
    state = _state(oauth.start_install(env.store, "t2", CFG))
    with pytest.raises(oauth.OAuthError, match="workspace_bound_elsewhere"):
        oauth.handle_callback(env.store, env.crm, env.cipher, code="c2", state=state)


def test_tokens_are_encrypted_at_rest():
    pytest.importorskip("cryptography")
    cipher = oauth.AesGcmCipher(os.urandom(32))
    a, b = cipher.encrypt("secret-token"), cipher.encrypt("secret-token")
    assert a != b and "secret-token" not in a
    assert cipher.decrypt(a) == "secret-token"


@pytest.fixture
def keyed(env):
    plaintext, key_hash = actions.issue_api_key()
    env.store.set_api_key_hash("t1", key_hash)
    env.crm.put_person(TOKEN, person("r1", emails=["old@example.com"]))
    return {"Authorization": f"Bearer {plaintext}"}


BODY = {"workspaceId": WS, "recordId": "r1", "object": "people"}


def test_action_auth_rules(env, keyed):
    finder = MockProspeoFinder({})
    call = lambda h, b: actions.enrich_email(env.store, env.crm, env.cipher, finder, h, b)  # noqa
    assert call({}, BODY)[0] == 401
    assert call({"Authorization": "Bearer wrong"}, BODY)[0] == 401
    assert call(keyed, dict(BODY, workspaceId="ws-other"))[0] == 403
    assert call(keyed, dict(BODY, object="companies"))[0] == 400


def test_enrich_puts_new_email_first_and_keeps_old_ones(env, keyed):
    url = "https://www.linkedin.com/in/r1-x"
    finder = MockProspeoFinder({url: "new@example.com"})
    status, reply = actions.enrich_email(env.store, env.crm, env.cipher, finder, keyed, BODY)
    assert status == 200 and reply["data"]["email"] == "new@example.com"
    assert env.crm.records[TOKEN]["r1"]["emails"] == ["new@example.com", "old@example.com"]
    status, _ = actions.enrich_email(env.store, env.crm, env.cipher, MockProspeoFinder({}),
                                     keyed, BODY)
    assert status == 404


def test_compose_refuses_unsafe_or_unknown_contacts(env, keyed):
    drafter = TemplateDrafter()
    assert actions.compose_outreach(env.store, drafter, keyed, BODY)[0] == 404
    sync.sync_from_crm(env.store, "t1", person("r1"))
    assert actions.compose_outreach(env.store, drafter, keyed, BODY)[1]["error"] == \
        "not_extracted_yet"
    sync.apply_extraction(env.store, "t1", "r1", {"narrative": "We shot a film together."})
    sync.sync_from_crm(env.store, "t1", person("r1", do_not_contact=True))
    assert actions.compose_outreach(env.store, drafter, keyed, BODY)[1]["error"] == \
        "do_not_contact"


def test_compose_returns_a_prefilled_gmail_url(env, keyed):
    sync.sync_from_crm(env.store, "t1", person("r1"))
    sync.apply_extraction(env.store, "t1", "r1", {"narrative": "We shot a film together."})
    status, reply = actions.compose_outreach(env.store, TemplateDrafter(), keyed,
                                             dict(BODY, latestEmailAddress="now@example.com"))
    assert status == 200
    query = urllib.parse.parse_qs(urllib.parse.urlparse(reply["data"]["url"]).query)
    assert query["to"] == ["now@example.com"]
    assert "\r\n" in query["body"][0] and query["su"][0] == reply["data"]["subject"]
