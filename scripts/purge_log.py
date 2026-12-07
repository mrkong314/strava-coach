#!/usr/bin/env python3
"""
purge_log.py -- one-off repair: remove the duplicate and stale managed
blocks that interrupted writes leave behind in the Craft Training Log.

Background: every section is written post-then-delete (new part blocks are
posted, then the old ones deleted). A write that dies part-way leaves old
and new blocks side by side. Normally the next successful write of that
section clears both, but in December 2026 the laps section fed its own
debris back into the next write, the document grew past 10,000 blocks and
Craft began rejecting every write with 429. This script takes the document
back to one clean set of blocks per section.

What it does, per section:
  detail_laps                      deleted outright when DROP_LAPS=1 (the
                                   default): laps are static per activity
                                   and the next sync refetches them from
                                   Intervals.icu. Otherwise treated as below.
  detail_activity, detail_wellness,
  detail_gym, detail_metrics,
  log_index                        keeps the write with the most part blocks
                                   (ties: newest _updated stamp) and deletes
                                   every other block of the section,
                                   including exact duplicate parts.
  everything else (events, records,
  weekly, athlete_constants, ...)  never touched; counts are reported only.

Dry run by default: set DRY_RUN=0 to delete. Deletes go in batches of 50
with retry on 429/5xx and a short pause between calls, so a run over a
very large document can take some minutes.

Env:
  CRAFT_API_BASE   e.g. https://connect.craft.do/links/XXXX/api/v1
  DRY_RUN          "1" (default) to report only, "0" to delete
  DROP_LAPS        "1" (default) to delete every detail_laps block
"""

import os
import re
import sys
import json
import time
from collections import defaultdict

import requests

CRAFT_API_BASE = os.environ["CRAFT_API_BASE"].rstrip("/")
DRY_RUN = os.environ.get("DRY_RUN", "1") != "0"
DROP_LAPS = os.environ.get("DROP_LAPS", "1") != "0"

KEEP_LATEST = ("detail_activity", "detail_wellness", "detail_gym",
               "detail_metrics", "log_index")
LAPS = "detail_laps"

RETRY_STATUSES = (429, 500, 502, 503, 504)
ATTEMPTS = 6
BACKOFF_S = 5                  # 5, 10, 20, 40, 80 s
READ_TIMEOUT = 600             # the document may be tens of MB
DELETE_BATCH = 50
PACE_S = 0.5


def _retry_after(r, default):
    try:
        return max(default, float(r.headers.get("Retry-After", "")))
    except ValueError:
        return default


def craft(method, path, params=None, json_body=None, timeout=60,
          ok_statuses=()):
    delay = BACKOFF_S
    for attempt in range(1, ATTEMPTS + 1):
        try:
            r = requests.request(method, f"{CRAFT_API_BASE}{path}",
                                 params=params or {}, json=json_body,
                                 timeout=timeout)
        except (requests.exceptions.ConnectionError,
                requests.exceptions.Timeout) as e:
            if attempt == ATTEMPTS:
                raise
            print(f"  {method} {path} -> {type(e).__name__}, "
                  f"retry in {delay}s", flush=True)
            time.sleep(delay)
            delay *= 2
            continue
        if r.status_code in RETRY_STATUSES and attempt < ATTEMPTS:
            wait = _retry_after(r, delay) if r.status_code == 429 else delay
            print(f"  {method} {path} -> {r.status_code}, retry in {wait:.0f}s",
                  flush=True)
            time.sleep(wait)
            delay *= 2
            continue
        if r.status_code in ok_statuses:
            return r
        if not r.ok:
            print(f"  {method} {path} -> {r.status_code}: {r.text[:300]}")
        r.raise_for_status()
        return r


def _walk(node, out):
    if isinstance(node, dict):
        out.append(node)
        for child in node.get("content", []) or []:
            _walk(child, out)
    elif isinstance(node, list):
        for child in node:
            _walk(child, out)


def _extract_json(markdown):
    if not markdown:
        return None
    text = markdown.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if m:
        text = m.group(1)
    if not text.startswith("{"):
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def plan_section(section, entries):
    """entries: list of (block_id, stamp, part). Returns (keep_ids, drop_ids,
    note)."""
    if section == LAPS and DROP_LAPS:
        return [], [e[0] for e in entries], "dropped (next sync refetches)"
    if section not in KEEP_LATEST and section != LAPS:
        return [e[0] for e in entries], [], "untouched"

    by_stamp = defaultdict(dict)          # stamp -> {part: block_id}
    extra = []                            # exact duplicate parts
    for bid, stamp, part in entries:
        if part in by_stamp[stamp]:
            extra.append(bid)
        else:
            by_stamp[stamp][part] = bid
    # Most parts wins (a write interrupted part-way has fewer parts than the
    # complete older set it failed to replace); ties go to the newest stamp.
    best = max(by_stamp, key=lambda s: (len(by_stamp[s]), s or ""))
    keep = list(by_stamp[best].values())
    drop = extra + [bid for s, parts in by_stamp.items() if s != best
                    for bid in parts.values()]
    note = (f"kept write {best} ({len(keep)} parts), "
            f"{len(by_stamp) - 1} older write(s) dropped")
    return keep, drop, note


def main():
    print(f"purge_log: dry_run={DRY_RUN} drop_laps={DROP_LAPS}", flush=True)
    docs = craft("GET", "/documents", timeout=60).json().get("items", [])
    live = [d for d in docs if not d.get("isDeleted")]
    if not live:
        print("No documents on the Craft connection.")
        return 1
    doc_id = live[0]["id"]

    print("Reading the document (this can take a while on a large Log)...",
          flush=True)
    t0 = time.time()
    blocks = []
    _walk(craft("GET", "/blocks", params={"id": doc_id},
                timeout=READ_TIMEOUT).json(), blocks)
    print(f"  {len(blocks)} blocks read in {time.time() - t0:.0f}s")

    sections = defaultdict(list)
    for b in blocks:
        d = _extract_json(b.get("markdown", ""))
        if d and d.get("_section") and b.get("id"):
            sections[d["_section"]].append(
                (b["id"], d.get("_updated") or "", d.get("_part", 0)))

    to_delete = []
    print(f"\n{'section':<20}{'blocks':>8}{'keep':>8}{'delete':>8}  note")
    for section in sorted(sections):
        keep, drop, note = plan_section(section, sections[section])
        print(f"{section:<20}{len(sections[section]):>8}{len(keep):>8}"
              f"{len(drop):>8}  {note}")
        to_delete.extend(drop)
    print(f"\n{len(to_delete)} block(s) to delete.")

    if DRY_RUN:
        print("Dry run: nothing deleted. Set DRY_RUN=0 to apply.")
        return 0

    done = 0
    for i in range(0, len(to_delete), DELETE_BATCH):
        batch = to_delete[i:i + DELETE_BATCH]
        craft("DELETE", "/blocks", json_body={"blockIds": batch},
              ok_statuses=(404,))
        done += len(batch)
        if done % 500 == 0 or done == len(to_delete):
            print(f"  deleted {done}/{len(to_delete)}", flush=True)
        time.sleep(PACE_S)
    print("Done. Run Sync Training Data next; it rebuilds detail_laps and "
          "the log_index.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
