"""Regenerate the synthetic fixtures in data/sample/. Fixed seed, nothing real.

Output: crm_fixture.json - two tenants, their CRM person records, an email-finder map.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from faker import Faker

SEED = 7
OUT = Path(__file__).resolve().parents[1] / "data" / "sample"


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


def main() -> None:
    fake = Faker()
    Faker.seed(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "crm_fixture.json").write_text(json.dumps(make_crm_fixture(fake), indent=2) + "\n")
    print(f"wrote fixtures to {OUT}")


if __name__ == "__main__":
    main()
