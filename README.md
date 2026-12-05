# My Closet

A personal tool that builds a catalog of the clothes you own by reading:

1. **Order emails** from the past three years, across any email accounts (Gmail, Outlook, Yahoo, iCloud, or others).
2. **Photos** from Google Photos, either a full Google Takeout export or photos you pick by hand.

Claude reads each order email and photo, pulls out the clothing, shoes, bags, and accessories, merges duplicates (for example, the jeans you bought in March and wore in 14 photos become one item), drops anything you returned, and builds a closet web page you can search and filter.

Everything is saved on your own computer in the `data/` folder. Nothing is uploaded anywhere except to Claude for reading.

![Closet page preview](docs/preview.png)

---

## How It Works

| Step | Command | What Happens |
| --- | --- | --- |
| 1 | `python -m closet emails` | Signs into each email account, finds order, shipping, and return emails from the past three years, and has Claude list the clothing items in each one. |
| 2 | `python -m closet photos-takeout <zips or folder>` or `python -m closet photos-pick` | Checks each photo for your face on your computer, then has Claude list what you are wearing and save a cropped picture of each item. |
| 3 | `python -m closet build` | Merges duplicates, removes returns, and creates `data/closet.html`. |

You can run steps 1 and 2 as many times as you like. Each email and photo is only read once, so reruns only pick up new ones.

---

## One-Time Setup

### 1. Install

You need Python 3.10 or newer.

```bash
git clone <this repo>
cd closet
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Connect Claude

Sign in with your Claude Console account (a free account at console.anthropic.com, separate from claude.ai):

```bash
ant auth login   # or put ANTHROPIC_API_KEY=... in your .env file
```

### 3. Add Your Email Accounts

```bash
cp config.example.yaml config.yaml
cp .env.example .env
```

Edit `config.yaml` with your email addresses, then put an **app password** for each account in `.env`. An app password is a separate password made just for apps like this one, so your real password is never stored.

| Provider | Where to Create an App Password |
| --- | --- |
| Gmail | Turn on 2-Step Verification, then go to myaccount.google.com/apppasswords. |
| Yahoo | Account Info, then Account Security, then Generate App Password. |
| iCloud | appleid.apple.com, then Sign-In and Security, then App-Specific Passwords. |
| Outlook / Hotmail | account.microsoft.com, then Security, then Advanced Security Options, then App Passwords. See the note below. |

**Note on Outlook:** Microsoft has been phasing out password sign-in for outside email apps on personal Outlook.com accounts. If Outlook sign-in fails, the easiest fix is to set up a rule in Outlook that forwards order emails to one of your other accounts, and scan that account instead.

### 4. Add Reference Photos of Yourself (Recommended)

In `config.yaml`, list two or three clear, front-facing photos of just you under `me_reference_photos`. This turns on **face matching**, explained below.

---

## Getting Your Photos In

### Option A: Google Takeout (Best for Your Whole Library)

1. Go to takeout.google.com.
2. Click **Deselect All**, then check only **Google Photos**.
3. Choose **Export Once**, file type `.zip`, and a large file size (50 GB) so you get fewer files.
4. Download the zip files into one folder. **No need to unzip them.**
5. Run:

```bash
python -m closet photos-takeout ~/Downloads/TakeoutZips --limit 50   # try 50 photos first
python -m closet photos-takeout ~/Downloads/TakeoutZips              # then run the rest
```

You can point it at a folder of zips, list the zip files directly (`photos-takeout takeout-001.zip takeout-002.zip`), or use a folder you already unzipped. Large exports use the zip64 format, which is fully supported, and photos are read straight from the zips without using extra disk space. If you switch between zipped and unzipped later, photos already scanned are not scanned again.

Only photos from the past three years are scanned. The tool reads each photo's date from the JSON files Takeout includes, even when a photo and its JSON end up in different zip parts.

### Option B: Pick Photos in Google Photos

Good for adding a handful of outfit photos at a time. Google requires a quick one-time setup:

1. Go to console.cloud.google.com and create a project (any name).
2. Under **APIs and Services**, enable the **Google Photos Picker API**.
3. Under **OAuth Consent Screen**, choose **External**, fill in the app name and your email, and add yourself as a **Test User**.
4. Under **Credentials**, choose **Create Credentials**, then **OAuth Client ID**, then **Desktop App**.
5. Download the JSON file and save it as `credentials/google_oauth_client.json`.

Then run:

```bash
python -m closet photos-pick
```

Your browser opens Google Photos. Select your photos, tap **Done**, and the tool takes it from there.

---

## Face Matching

When you add reference photos, the tool looks for your face in every photo **before** anything is sent to Claude:

- **Photos you are not in are skipped.** For most libraries that is the majority of photos (scenery, food, screenshots, other people), which cuts the cost and time of a full scan a lot.
- **In group photos, Claude is told which person is you**, so your friends' outfits stay out of your closet.
- **It is private and free.** Matching uses two small open source models from OpenCV that run on your computer. They download once (about 40 MB) into the `models/` folder. No face data is sent anywhere.

Before a big run, check that it recognizes you:

```bash
python -m closet face-test ~/Pictures/beach.jpg ~/Pictures/group-dinner.jpg ~/Pictures/sunset.jpg
```

You will see which photos it thinks you are in. If it misses photos of you, lower `face_match_threshold` in `config.yaml` (for example to 0.30). If it matches friends as you, raise it (for example to 0.45). After changing it, add `--rescan-skipped` to your next photo run to recheck photos that were skipped.

**Mirror selfies:** if your phone covers your face, there is no face to match, so those photos are skipped by default. Set `keep_photos_without_faces: true` to scan every photo with no face in it. That catches mirror selfies and flat lays but also sends scenery and screenshots, so it costs more.

To turn face matching off for one run, add `--no-face-match`.

---

## Build and Open Your Closet

```bash
python -m closet build
```

Open `data/closet.html` in any browser. You can:

- Filter by category, brand, color, and source (order emails, photos, or both)
- Search by name, brand, color, or store
- Sort by category, most photographed, newest, or price
- Click any item to see its details

---

## Your Closet on Your Phone

There is a private **My Closet** app that runs inside Claude, so it works on any phone through the Claude app or claude.ai, with nothing to install. Only you can see it.

1. Run `python -m closet build`. Besides the web page, it creates `data/closet-backup.json` with every item and a small picture of each.
2. Send that file to your phone (AirDrop, iCloud Drive, Google Drive, or email).
3. Open My Closet in the Claude app and tap **Import Backup**.

In the app you can:

- Search and filter by category, and see favorites or items you no longer have
- Edit any item, add notes, mark favorites, and add new pieces with a photo from your camera roll
- Mark items as **Donated**, **Sold**, or **Lost** instead of deleting them
- **Back Up** to save a full copy (items, edits, and pictures) as one file, which you can import again later
- **Export Spreadsheet** to save a CSV that opens in Excel, Numbers, or Google Sheets

When you rebuild on your computer and import again, new items are added and your edits on the phone (status, favorites, notes) are kept. The app's code is in `phone-app/index.html`.

---

## Cost and Time

The tool uses Claude Opus 5.5 by default (you can change `model` in `config.yaml`). Rough estimates, which vary with email length and photo detail:

| What | Approximate Cost |
| --- | --- |
| Each order email | 2 to 4 cents |
| Each photo sent to Claude | 1 to 2 cents |
| Each photo skipped by face matching | Free |
| Merge step | Under $1 for most closets |

Three years of orders across three inboxes is usually a few hundred emails. A full photo library can be tens of thousands of photos, so start with `--limit` and check the results before scanning everything.

---

## Good to Know

- **Privacy:** Your emails and photos you appear in go to Claude only to be read. Face matching happens on your computer. Your passwords, config, and closet data are in `.gitignore` and stay on your computer.
- **Returns:** If the tool finds a return or refund email for an item, and the item never shows up in a photo, it is left out of the closet.
- **Refusal fallback:** If Claude's safety filter declines to read a photo or email, the request is automatically retried on a fallback model. This is set in `closet/ai.py` and can be turned off there.
- **Start over:** Delete the `data/` folder to rebuild from scratch.

## Running the Tests

```bash
pip install pytest
python -m pytest -q
```

The tests use a fake Claude server, so they run offline and cost nothing.
