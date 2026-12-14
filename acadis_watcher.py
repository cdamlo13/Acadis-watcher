#!/usr/bin/env python3
"""
Missouri Acadis course watcher.

Opens the public "Available Training" list, steps through every results page,
and sends a phone notification (via ntfy.sh) when a NEW listing matching your
keywords appears. It also alerts you if the total number of listings changes
(a safety net in case a course title doesn't contain your keywords).

SETUP (one time)
  pip install requests playwright
  playwright install chromium
  Install the free "ntfy" app on your phone, subscribe to a long random topic
  name, and put that name in NTFY_TOPIC below.

USE
  python acadis_watcher.py --test    # sends a test notification
  python acadis_watcher.py --debug   # prints everything it sees (use this first!)
  python acadis_watcher.py           # normal run; schedule every 10 minutes

It only notifies you. It does not log in or register you for anything.
"""

import hashlib
import json
import os
import re
import sys
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

# ------------------------- EDIT THESE -------------------------
URL = "https://modfs.acadisonline.com/AcadisViewer/Registration/ListOfAvailableTraining"

KEYWORDS = [
    "driver/operator",
    "driver operator",
    "driver-operator",
    "fire inspector",
    "fire investigator",
]

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "change-me-to-something-long-and-random")
# --------------------------------------------------------------

STATE_FILE = Path(__file__).with_name("acadis_state.json")
DEBUG = "--debug" in sys.argv


def notify(title: str, message: str) -> None:
    r = requests.post(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": title, "Priority": "high", "Click": URL},
        timeout=15,
    )
    r.raise_for_status()


def get_all_pages_text() -> tuple[list[str], int | None]:
    """Return every text line from all result pages, plus the total listing count."""
    lines: list[str] = []
    total = None

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(URL, wait_until="networkidle", timeout=60000)
        page.wait_for_selector("text=Showing", timeout=30000)

        body = page.inner_text("body")
        m = re.search(r"of\s+(\d+)", body[body.find("Showing"):][:80]) if "Showing" in body else None
        if m:
            total = int(m.group(1))
        lines += body.splitlines()

        # Find how many pages there are from the "1 2 3 4" pager.
        page_numbers = set()
        for a in page.locator("a").all():
            t = (a.inner_text() or "").strip()
            if t.isdigit():
                page_numbers.add(int(t))
        last_page = max(page_numbers) if page_numbers else 1

        for n in range(2, last_page + 1):
            try:
                page.locator("a", has_text=re.compile(rf"^\s*{n}\s*$")).first.click()
                page.wait_for_load_state("networkidle")
                page.wait_for_timeout(1500)
                lines += page.inner_text("body").splitlines()
            except Exception as e:
                print(f"[warn] couldn't open results page {n}: {e}")

        browser.close()

    clean = [re.sub(r"\s+", " ", ln).strip() for ln in lines]
    return [ln for ln in clean if ln], total


def fp(s: str) -> str:
    return hashlib.sha1(s.lower().encode()).hexdigest()


def main() -> None:
    if "--test" in sys.argv:
        notify("Acadis watcher test", "If you see this, notifications work.")
        print("Test notification sent.")
        return

    lines, total = get_all_pages_text()
    kws = [k.lower() for k in KEYWORDS]
    hits = sorted({ln for ln in lines if any(k in ln.lower() for k in kws)})

    if DEBUG:
        print(f"Total listings reported by site: {total}")
        print(f"Lines captured: {len(lines)}")
        print("Keyword matches:")
        for h in hits:
            print("  -", h)

    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else None
    first_run = state is None
    seen = set(state["seen"]) if state else set()
    last_total = state["total"] if state else None

    new = [h for h in hits if fp(h) not in seen]
    messages = []
    if new:
        messages.append("New matching class(es):\n" + "\n".join(new[:6]))
    if total is not None and last_total is not None and total != last_total:
        messages.append(f"Listing count changed: {last_total} -> {total}")

    if messages and not first_run:
        notify("Acadis: new training posted", "\n\n".join(messages))
        print("[notify] sent")
    else:
        print(f"[ok] {len(hits)} matches, {len(new)} new, total={total}")

    STATE_FILE.write_text(json.dumps(
        {"seen": sorted(seen | {fp(h) for h in hits}), "total": total}, indent=2))

    if first_run:
        print("First run: baseline saved. You'll be alerted about NEW listings from now on.")


if __name__ == "__main__":
    main()

# SCHEDULING (every 10 minutes)
#   Mac/Linux: crontab -e  ->  */10 * * * * /usr/bin/python3 /full/path/acadis_watcher.py >> /tmp/acadis.log 2>&1
#   Windows:   Task Scheduler -> repeat every 10 minutes -> python.exe C:\full\path\acadis_watcher.py
