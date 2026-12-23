import csv
import os
import time
import requests

# --- CONFIGURATION ---
API_URL = "https://script.google.com/macros/s/AKfycbyAGBPqxuuqIc2Hgd4yv2-472PGPovNz-fNJ6EZLl3XnASLR-6xhXw5xuRXVJ1uSXrUTQ/exec"
UID = "research_user_01"
INPUT_FILE = "words.txt"
OUTPUT_FILE = "bangla_marma.csv"
DELAY_SECONDS = 2.0               # Pause between requests
MAX_WORDS = 200                   # Batch size per run (set to 5 for first test)
# ---------------------

def load_already_done(output_path):
    """Read already-processed Bangla words so the script resumes cleanly."""
    done = set()
    if os.path.exists(output_path):
        with open(output_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row.get("bangla"):
                    done.add(row["bangla"])
    return done

def fetch_translation(session, word, retries=3):
    """Query the Apps Script API with retry and backoff."""
    params = {"q": word, "uid": UID}
    for attempt in range(retries):
        try:
            resp = session.get(API_URL, params=params, timeout=20)
            if resp.status_code == 429:
                wait = 10 * (attempt + 1)
                print(f"Rate limited (429). Waiting {wait}s...")
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            wait = 3 * (attempt + 1)
            print(f"Error on '{word}' (attempt {attempt + 1}/{retries}): {e}. Retrying in {wait}s...")
            time.sleep(wait)
    return None

def extract_marma_fields(data):
    """Safely extract marma and burmese fields from JSON response."""
    if not data:
        return "", ""
    if isinstance(data, list) and len(data) > 0:
        item = data[0]
    elif isinstance(data, dict):
        if "results" in data and isinstance(data["results"], list) and data["results"]:
            item = data["results"][0]
        else:
            item = data
    else:
        return "", ""

    marma = item.get("marma", "") if isinstance(item, dict) else ""
    burmese = item.get("burmese", "") if isinstance(item, dict) else ""
    return marma, burmese

def main():
    done_words = load_already_done(OUTPUT_FILE)
    print(f"Resuming: {len(done_words)} words already saved in {OUTPUT_FILE}.")

    with open(INPUT_FILE, "r", encoding="utf-8-sig") as f:
        words = [line.strip() for line in f if line.strip()]

    file_exists = os.path.exists(OUTPUT_FILE) and os.path.getsize(OUTPUT_FILE) > 0
    session = requests.Session()
    processed_this_run = 0

    with open(OUTPUT_FILE, "a", encoding="utf-8", newline="") as out_f:
        writer = csv.DictWriter(out_f, fieldnames=["bangla", "marma", "burmese", "raw_json"])
        if not file_exists:
            writer.writeheader()

        for word in words:
            if word in done_words:
                continue
            if MAX_WORDS and processed_this_run >= MAX_WORDS:
                print(f"Reached batch limit of {MAX_WORDS} words.")
                break

            data = fetch_translation(session, word)
            marma, burmese = extract_marma_fields(data)

            writer.writerow({
                "bangla": word,
                "marma": marma,
                "burmese": burmese,
                "raw_json": str(data) if data is not None else "ERROR"
            })
            out_f.flush()

            done_words.add(word)
            processed_this_run += 1
            print(f"[{processed_this_run}] {word} -> {marma}")

            time.sleep(DELAY_SECONDS)

if __name__ == "__main__":
    main()
