#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx"]
# ///
"""
Build the policy search index from policies/*.md.

    make policy-index            # needs the AZURE_* values from deploy/azure/create-rag.sh

One `##` section becomes one document: each is a single rule, short enough to
retrieve, quote and cite whole, so there is nothing to split or overlap.

Safe to re-run, and the way to recover if Azure removes an idle free search
service. Sections are upserted by ID and ones no longer in the files are removed.
Costs a few thousand embedding tokens, well under a hundredth of a cent.
"""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
API_VERSION = "2025-09-01"
DIMENSIONS = 1536


def load_env() -> dict[str, str]:
    env = dict(os.environ)
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                env.setdefault(key.strip(), value.strip())
    return env


def read_sections() -> list[dict]:
    sections = []
    for path in sorted((ROOT / "policies").glob("*.md")):
        if path.name == "README.md":
            continue
        _, front, body = path.read_text().split("---", 2)
        policy = re.search(r"(?m)^title: (.+)$", front)[1].strip()
        effective = re.search(r"(?m)^effective: (.+)$", front)[1].strip()
        for section, title, text in re.findall(
            r"(?ms)^## ([A-Z]{3}-\d+) (.+?)\n(.*?)(?=^## |\Z)", body
        ):
            sections.append({
                "id": section, "title": title.strip(), "policy": policy,
                "effective": effective, "content": text.strip(),
            })
    return sections


def index_definition(name: str) -> dict:
    def text(field: str, **extra) -> dict:
        return {"name": field, "type": "Edm.String", "searchable": True,
                "analyzer": "en.microsoft", **extra}

    return {
        "name": name,
        "fields": [
            {"name": "id", "type": "Edm.String", "key": True},
            text("title"), text("policy"), text("content"),
            {"name": "effective", "type": "Edm.String", "searchable": False},
            {"name": "vector", "type": "Collection(Edm.Single)", "searchable": True,
             "retrievable": False, "stored": False, "dimensions": DIMENSIONS,
             "vectorSearchProfile": "default"},
        ],
        "vectorSearch": {
            "algorithms": [{"name": "hnsw", "kind": "hnsw",
                            "hnswParameters": {"metric": "cosine"}}],
            "profiles": [{"name": "default", "algorithm": "hnsw"}],
        },
        "semantic": {"configurations": [{
            "name": "default",
            "prioritizedFields": {
                "titleField": {"fieldName": "title"},
                "prioritizedContentFields": [{"fieldName": "content"}],
                "prioritizedKeywordsFields": [{"fieldName": "policy"}],
            },
        }]},
    }


def check(response: httpx.Response) -> dict:
    if response.is_error:
        sys.exit(f"  {response.request.method} {response.request.url.path}: "
                 f"HTTP {response.status_code} {response.text[:400]}")
    return response.json() if response.content else {}


def main() -> int:
    env = load_env()
    needed = ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "AZURE_SEARCH_ENDPOINT",
              "AZURE_SEARCH_ADMIN_KEY")
    if missing := [k for k in needed if not env.get(k)]:
        sys.exit(f"  not set: {', '.join(missing)}. Run deploy/azure/create-rag.sh first.")
    name = env.get("AZURE_SEARCH_INDEX") or "policies"
    sections = read_sections()

    with httpx.Client(timeout=30) as http:
        embedded = check(http.post(
            f"{env['AZURE_OPENAI_ENDPOINT'].rstrip('/')}/openai/v1/embeddings",
            headers={"api-key": env["AZURE_OPENAI_API_KEY"]},
            json={
                "model": env.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT") or "text-embedding-3-small",
                # The headings carry words the rule itself often leaves out.
                "input": [f"{s['policy']}: {s['title']}\n{s['content']}" for s in sections],
            },
        ))
        for item in embedded["data"]:
            sections[item["index"]]["vector"] = item["embedding"]

        index = f"{env['AZURE_SEARCH_ENDPOINT'].rstrip('/')}/indexes/{name}"
        search = {"headers": {"api-key": env["AZURE_SEARCH_ADMIN_KEY"]},
                  "params": {"api-version": API_VERSION}}
        check(http.put(index, json=index_definition(name), **search))

        def ids() -> set[str]:
            found = check(http.post(f"{index}/docs/search", **search,
                                    json={"search": "*", "select": "id", "top": 1000}))
            return {row["id"] for row in found["value"]}

        wanted = {s["id"] for s in sections}
        actions = [{"@search.action": "mergeOrUpload", **s} for s in sections]
        actions += [{"@search.action": "delete", "id": gone} for gone in ids() - wanted]
        done = check(http.post(f"{index}/docs/index", json={"value": actions}, **search))
        if failed := [r["key"] for r in done["value"] if not r["status"]]:
            sys.exit(f"  not indexed: {', '.join(failed)}")

        # Writes become searchable a moment later; don't report success before then.
        for _ in range(20):
            if ids() == wanted:
                break
            time.sleep(0.5)
        else:
            sys.exit("  the index did not catch up within 10s; check it before relying on it")

    print(f"  indexed {len(sections)} sections into '{name}' "
          f"({embedded['usage']['total_tokens']:,} tokens embedded)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
