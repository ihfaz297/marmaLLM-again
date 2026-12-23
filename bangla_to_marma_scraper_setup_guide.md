# Bangla-to-Marma Batch Scraper Setup Guide

This guide covers the complete, start-to-finish procedure—from creating the repository and pulling the Bangla wordlist to running a local test and automating batch scraping on GitHub Actions.

---

## Step 1: Create the Repository Locally

Open your terminal (Command Prompt / PowerShell / VS Code terminal) and create a project folder, initialize Git, and create the required subdirectories:

```powershell
mkdir bangla-marma-scraper
cd bangla-marma-scraper
mkdir -p .github\workflows
git init
```

*(Alternatively, create a new empty repository on GitHub under `ihfaz297` first, then `git clone` it and work inside it.)*

---

## Step 2: Download & Clean the Bangla Wordlist

Pull a plain-text Bangla wordlist directly into your folder as `words.txt`. Using PowerShell on Windows (using `MinhasKamal/BengaliDictionary`'s 40k wordlist as a solid starting point):

```powershell
Invoke-WebRequest -Uri "https://raw.githubusercontent.com/MinhasKamal/BengaliDictionary/master/BengaliWordList_40.txt" -OutFile "words.txt"
```

*(If you want smaller/larger lists later, swap `40` for `48`, `112`, or `439`, or download `words.txt` manually from the GitHub repository and place it in the root folder.)*

To double-check the file is UTF-8 and clean (no blank lines or duplicates), run this one-liner in Python:

```powershell
python -c "lines = list(dict.fromkeys(l.strip() for l in open('words.txt', encoding='utf-8') if l.strip())); open('words.txt', 'w', encoding='utf-8').write('\n'.join(lines) + '\n'); print(f'Total unique words: {len(lines)}')"
```

---

## Step 3: Create `requirements.txt` and `scrape.py`

Create `requirements.txt`:

```text
requests
```

Create `scrape.py` in the root folder:

```python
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
        with open(output_path, "r", encoding="utf-8") as f:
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

    with open(INPUT_FILE, "r", encoding="utf-8") as f:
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
```

---

## Step 4: Run a Quick Local Test (5 Words)

Before automating anything, test it locally to make sure the API URL is exact and inspect the actual JSON structure:

1. Temporarily set `MAX_WORDS = 5` in `scrape.py`.
2. Install `requests` and run the script:
   ```powershell
   pip install -r requirements.txt
   python scrape.py
   ```
3. Open `bangla_marma.csv` and check the `raw_json` column:
   - If `marma` and `burmese` are filled in properly, you're good to go.
   - If they're blank even though `raw_json` has data, adjust `extract_marma_fields()` to match the exact JSON keys you see.
4. Change `MAX_WORDS` back to `200` (or `100` if you want smaller, gentler batches).

---

## Step 5: Add the GitHub Actions Workflow

Create `.github/workflows/scrape_marma.yml`:

```yaml
name: Batch Scrape Bangla to Marma

on:
  schedule:
    # Runs every 6 hours (00:00, 06:00, 12:00, 18:00 UTC)
    - cron: '0 */6 * * *'
  workflow_dispatch: # Allows manual runs from the Actions tab

permissions:
  contents: write

jobs:
  scrape:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install dependencies
        run: pip install -r requirements.txt

      - name: Run scraper batch
        run: python scrape.py

      - name: Commit and push updated CSV
        run: |
          git config --local user.email "github-actions[bot]@users.noreply.github.com"
          git config --local user.name "github-actions[bot]"
          git add bangla_marma.csv
          if git diff --staged --quiet; then
            echo "No new rows to commit."
          else
            git commit -m "Update bangla_marma.csv with latest batch"
            git push
          fi
```

---

## Step 6: Push to GitHub & Turn On Write Permissions

1. Create a new repository on GitHub (e.g., `bangla-marma-scraper`) if you haven't already.
2. Push your files:
   ```powershell
   git add .
   git commit -m "Initial setup with Bangla wordlist and scraper"
   git branch -M main
   git remote add origin https://github.com/ihfaz297/bangla-marma-scraper.git
   git push -u origin main
   ```
3. On GitHub, go to your repo → **Settings** → **Actions** → **General** → scroll to **Workflow permissions**.
4. Select **Read and write permissions** and click **Save**.

---

## Step 7: Trigger & Monitor

1. Go to the **Actions** tab → click **Batch Scrape Bangla to Marma** → click **Run workflow**.
2. Once it finishes, refresh your repo's `main` branch—`bangla_marma.csv` will have the newly appended rows.
3. From here, it will run automatically every 6 hours, picking up where it left off until `words.txt` is finished.

> **Rate-limit fallback:** If the Actions logs start showing HTTP `429` errors or HTML pages instead of JSON (since GitHub runner IPs are shared), bump `DELAY_SECONDS` up to `4.0`–`5.0` and drop `MAX_WORDS` to `50`–`100`.