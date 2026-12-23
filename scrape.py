#!/usr/bin/env python3
"""Bangla -> Marma/Burmese scraper.

Rate-limited, resumable, and git-checkpointing. Safe to run locally/Termux
(checkpoints are skipped outside a git repo) or in GitHub Actions.
"""

import csv
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from collections import deque

import requests

# --- CONFIGURATION ---
API_URL = "https://script.google.com/macros/s/AKfycbyAGBPqxuuqIc2Hgd4yv2-472PGPovNz-fNJ6EZLl3XnASLR-6xhXw5xuRXVJ1uSXrUTQ/exec"
UID = "research_user_01"
INPUT_FILE = "words.txt"
OUTPUT_FILE = "bangla_marma.csv"

DELAY_MIN = 3.0            # jittered delay between words (seconds)
DELAY_MAX = 5.0
MAX_PER_MINUTE = 15        # hard cap on requests per rolling 60s window
COOLDOWN_SECONDS = 70      # wait after API rate-limit error, then one retry

MAX_WORDS = 10000          # safety cap (the time budget usually governs)
BUDGET_SECONDS = 330 * 60  # stop cleanly before the 6h runner hard limit
CHECKPOINT_EVERY = 100     # git commit+push every N words
CHECKPOINT_SECONDS = 600   # ...or every 10 minutes, whichever comes first
# ---------------------

_req_times = deque()


def throttle():
    """Enforce MAX_PER_MINUTE requests per rolling 60s window."""
    now = time.time()
    while _req_times and now - _req_times[0] >= 60.0:
        _req_times.popleft()
    if len(_req_times) >= MAX_PER_MINUTE:
        wait = 61.0 - (now - _req_times[0])
        if wait > 0:
            print(f"  [throttle] {MAX_PER_MINUTE}/min cap hit, waiting {wait:.1f}s", flush=True)
            time.sleep(wait)
            now = time.time()
            while _req_times and now - _req_times[0] >= 60.0:
                _req_times.popleft()
    _req_times.append(time.time())


def load_already_done(output_path):
    done = set()
    if os.path.exists(output_path):
        with open(output_path, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row.get("bangla"):
                    done.add(row["bangla"])
    return done


def fetch_translation(session, word):
    """Return data dict, or None if the batch must stop (persistent rate limit)."""
    params = {"q": word, "uid": UID}
    for attempt in (1, 2):
        throttle()
        try:
            resp = session.get(API_URL, params=params, timeout=20)
            if resp.status_code == 429:
                wait = COOLDOWN_SECONDS * attempt
                print(f"HTTP 429 on '{word}', waiting {wait}s...", flush=True)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            wait = 5 * attempt
            print(f"Network error on '{word}' (attempt {attempt}/2): {e}; wait {wait}s", flush=True)
            time.sleep(wait)
            continue

        if isinstance(data, dict) and data.get("status") == "error":
            if attempt == 1:
                print(f"API rate-limit on '{word}': {data.get('message')}", flush=True)
                print(f"  Cooling down {COOLDOWN_SECONDS}s, then one retry...", flush=True)
                time.sleep(COOLDOWN_SECONDS)
                continue
            print("Still rate-limited after cooldown — stopping batch.", flush=True)
            return None
        return data
    return None


def extract_fields(data):
    if not isinstance(data, dict) or data.get("status") != "results":
        return "", "", ""
    results = data.get("results")
    if not isinstance(results, list) or not results:
        return "", "", ""
    item = results[0]
    return item.get("marma", ""), item.get("burmese", ""), item.get("bangla", "")


# --- git checkpointing (no-op outside a git repo / without git) ---

def _in_git_repo():
    return bool(shutil.which("git")) and os.path.isdir(".git")


def git_checkpoint(note=""):
    if not _in_git_repo():
        return False

    def run(args):
        return subprocess.run(args, capture_output=True, text=True)

    try:
        st = run(["git", "status", "--porcelain", "--", OUTPUT_FILE])
        if not st.stdout.strip():
            return True  # nothing to commit

        run(["git", "add", "--", OUTPUT_FILE])
        msg = f"scrape: checkpoint {note}".strip()
        c = run(["git", "commit", "-m", msg])
        if c.returncode != 0:
            return False

        for attempt in range(3):
            p = run(["git", "push"])
            if p.returncode == 0:
                print(f"  [git] checkpoint pushed {note}".strip(), flush=True)
                return True
            print(f"  [git] push failed, pulling --rebase and retrying...", flush=True)
            pr = run(["git", "pull", "--rebase", "--autostash"])
            if pr.returncode != 0:
                run(["git", "rebase", "--abort"])
            time.sleep(5 * (attempt + 1))
        print("  [git] push failed after retries", flush=True)
        return False
    except Exception as e:
        print(f"  [git] checkpoint error: {e}", flush=True)
        return False


def _handle_term(signum, frame):
    print(f"Signal {signum} received — checkpointing and exiting.", flush=True)
    git_checkpoint("sigterm")
    sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, _handle_term)
    signal.signal(signal.SIGINT, _handle_term)

    start_time = time.time()
    last_checkpoint = start_time

    done_words = load_already_done(OUTPUT_FILE)
    print(f"Resuming: {len(done_words)} words already saved.", flush=True)

    with open(INPUT_FILE, "r", encoding="utf-8-sig") as f:
        words = [l.strip() for l in f if l.strip()]

    file_exists = os.path.exists(OUTPUT_FILE) and os.path.getsize(OUTPUT_FILE) > 0
    session = requests.Session()
    processed = 0
    hits = 0
    stop_reason = "complete"

    with open(OUTPUT_FILE, "a", encoding="utf-8", newline="") as out_f:
        writer = csv.DictWriter(
            out_f, fieldnames=["bangla", "marma", "burmese", "bangla_pos", "raw_json"]
        )
        if not file_exists:
            writer.writeheader()

        for word in words:
            if word in done_words:
                continue

            if MAX_WORDS and processed >= MAX_WORDS:
                stop_reason = f"batch limit ({MAX_WORDS})"
                break

            if time.time() - start_time > BUDGET_SECONDS:
                stop_reason = "time budget"
                print("Time budget reached — stopping cleanly.", flush=True)
                break

            data = fetch_translation(session, word)
            if data is None:
                stop_reason = "rate limit"
                print(f"STOPPED before '{word}' — rerun later to continue.", flush=True)
                break

            marma, burmese, bangla_pos = extract_fields(data)
            if marma:
                hits += 1
            writer.writerow({
                "bangla": word,
                "marma": marma,
                "burmese": burmese,
                "bangla_pos": bangla_pos,
                "raw_json": json.dumps(data, ensure_ascii=False),
            })
            out_f.flush()
            done_words.add(word)
            processed += 1
            mark = "OK" if marma else "--"
            print(f"[{processed}] {mark} {word} -> {marma or '(none)'}", flush=True)

            if processed % CHECKPOINT_EVERY == 0 or (time.time() - last_checkpoint) > CHECKPOINT_SECONDS:
                git_checkpoint(f"({processed} processed)")
                last_checkpoint = time.time()

            time.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

    git_checkpoint(f"final ({processed} processed, stop: {stop_reason})")

    if processed:
        print(
            f"Run done: {processed} words, {hits} hits ({100 * hits / processed:.0f}% yield), "
            f"stop: {stop_reason}, elapsed: {(time.time() - start_time) / 60:.1f} min",
            flush=True,
        )


if __name__ == "__main__":
    main()
