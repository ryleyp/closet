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
| 2 | `python -m closet photos-takeout <folder>` or `python -m closet photos-pick` | Has Claude look at each photo, list what you are wearing, and save a cropped picture of each item. |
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

### 4. (Optional) Add Reference Photos of Yourself

In `config.yaml`, list two or three clear photos of yourself under `me_reference_photos`. This helps Claude only catalog outfits **you** are wearing, not your friends' outfits in group photos.

---

## Getting Your Photos In

### Option A: Google Takeout (Best for Your Whole Library)

1. Go to takeout.google.com.
2. Click **Deselect All**, then check only **Google Photos**.
3. Choose **Export Once**, file type `.zip`, and a large file size (50 GB) so you get fewer files.
4. Download and unzip everything into one folder.
5. Run:

```bash
python -m closet photos-takeout ~/Downloads/Takeout --limit 50   # try 50 photos first
python -m closet photos-takeout ~/Downloads/Takeout              # then run the rest
```

Only photos from the past three years are scanned. The tool reads the date from the JSON files Takeout includes next to each photo.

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

## Cost and Time

The tool uses Claude Opus 5.5 by default (you can change `model` in `config.yaml`). Rough estimates, which vary with email length and photo detail:

| What | Approximate Cost |
| --- | --- |
| Each order email | 2 to 4 cents |
| Each photo | 1 to 2 cents |
| Merge step | Under $1 for most closets |

Three years of orders across three inboxes is usually a few hundred emails. A full photo library can be tens of thousands of photos, so start with `--limit` and check the results before scanning everything.

---

## Good to Know

- **Privacy:** Your emails and photos go to Claude only to be read. Your passwords, config, and closet data are in `.gitignore` and stay on your computer.
- **Returns:** If the tool finds a return or refund email for an item, and the item never shows up in a photo, it is left out of the closet.
- **Refusal fallback:** If Claude's safety filter declines to read a photo or email, the request is automatically retried on a fallback model. This is set in `closet/ai.py` and can be turned off there.
- **Start over:** Delete the `data/` folder to rebuild from scratch.

## Running the Tests

```bash
pip install pytest
python -m pytest -q
```

The tests use a fake Claude server, so they run offline and cost nothing.
