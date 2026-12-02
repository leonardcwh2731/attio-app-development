"""Regenerate the synthetic fixtures in data/sample/. Fixed seed, nothing real.

Outputs:
* crm_fixture.json   - two tenants, their CRM person records, an email-finder map
* mcp_dataset.json   - clients and contacts the read-only MCP server answers from
"""

from __future__ import annotations

import json
import random
import re
from datetime import date
from pathlib import Path

from faker import Faker

SEED = 7
OUT = Path(__file__).resolve().parents[1] / "data" / "sample"

COMPANIES = ["Acme Studio", "Northwind Media", "Globex Creative", "Initech Labs",
             "Umbrella Brands", "Hooli Retail", "Vandelay Goods", "Stark Outdoor"]
STAGES = ["suggested", "reached_out", "replied", "meeting", "bounced"]
STAGE_WEIGHTS = [5, 4, 2, 1, 1]  # example values
WINDOW = (date(2026, 7, 1), date(2026, 11, 30))


def _local(first: str, last: str) -> str:
    clean = [re.sub(r"[^a-z]", "", n.lower()) for n in (first, last)]
    return ".".join(clean)


def _person(fake: Faker, rid: str) -> dict:
    first, last = fake.first_name(), fake.last_name()
    slug = _local(first, last).replace(".", "-") + "-" + fake.lexify("????").lower()
    return {
        "object": "people",
        "record_id": rid,
        "name": f"{first} {last}",
        "emails": [f"{_local(first, last)}@example.com"],
        "linkedin": f"https://www.linkedin.com/in/{slug}-example",
        "relationship_type": None,
        "source": None,
        "do_not_contact": False,
    }


def make_crm_fixture(fake: Faker) -> dict:
    tenants = [
        {"tenant_id": "tenant-a", "display_name": "Demo Agency A", "workspace_id": "ws-0001",
         "access_token": "demo-access-token-a", "webhook_secret": "demo-signing-secret-a"},
        {"tenant_id": "tenant-b", "display_name": "Demo Agency B", "workspace_id": "ws-0002",
         "access_token": "demo-access-token-b", "webhook_secret": "demo-signing-secret-b"},
    ]
    people = [_person(fake, f"rec-{i:03d}") for i in range(1, 7)]
    people.append({"object": "companies", "record_id": "rec-co-1", "name": "Acme Studio"})
    finder = {p["linkedin"]: p["emails"][0].replace("@", ".new@")
              for p in people[:4] if p["object"] == "people"}
    return {"tenants": tenants, "people": people, "email_finder": finder}


def make_mcp_dataset(fake: Faker) -> dict:
    rng = random.Random(SEED)
    clients = [
        {"client_id": f"client-{i}", "name": f"Demo Agency {chr(64 + i)}",
         "crm": crm, "dashboard_token": f"dtok-{fake.lexify('????????????????')}"}
        for i, crm in ((1, "attio"), (2, "none"), (3, "attio"))
    ]
    contacts = []
    for client in clients:
        for _ in range(rng.randint(18, 30)):
            first, last = fake.first_name(), fake.last_name()
            suggested = fake.date_between_dates(WINDOW[0], WINDOW[1]).isoformat()
            contacts.append({
                "client_id": client["client_id"],
                "full_name": f"{first} {last}",
                "work_email": f"{_local(first, last)}@example.com",
                "company": rng.choice(COMPANIES),
                "title": fake.job(),
                "tier": rng.choice("ABC"),
                "suggested_on": suggested if rng.random() < 0.8 else None,
                "outcome_stage": rng.choices(STAGES, STAGE_WEIGHTS)[0],
            })
    return {"clients": clients, "contacts": contacts}


def main() -> None:
    fake = Faker()
    Faker.seed(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "crm_fixture.json").write_text(json.dumps(make_crm_fixture(fake), indent=2) + "\n")
    (OUT / "mcp_dataset.json").write_text(json.dumps(make_mcp_dataset(fake), indent=2) + "\n")
    print(f"wrote fixtures to {OUT}")


if __name__ == "__main__":
    main()
