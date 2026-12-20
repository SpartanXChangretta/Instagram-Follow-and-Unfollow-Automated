# Instagram Bulk Follow/Unfollow Tool

Manage your own Instagram account in bulk: unfollow everyone, unfollow a set
number, unfollow only people who don't follow you back, or follow accounts
from a target list — with safety pacing built in so your account doesn't get
action-blocked.

## Setup (already done on this machine)

```
pip install -r requirements.txt
```

## Credentials

Open `.env` in this folder and fill in your username and password:

```
IG_USERNAME=youraccount
IG_PASSWORD=yourpassword
```

The password is only sent to Instagram's login; after the first login a
`session.json` keeps you signed in. If you leave `.env` empty, the tool
prompts you instead. If Instagram raises a security challenge, approve the
"It was me" prompt in the app and run it again.

**`.env` and `session.json` are secrets — never share this folder.**

## Notebook version (easiest)

Open `insta_tool.ipynb` and run the cells top to bottom. Start Jupyter with:

```
python -m notebook
```

(or just open the file in VS Code). The Stop button is always safe —
progress is saved and re-running the cell resumes.

## Command-line version

```
python insta_tool.py login
```

## Commands

```
python insta_tool.py stats
```
Shows following/followers counts and how many people don't follow you back.
Also saves full username lists to `data\following.txt`, `data\followers.txt`
and `data\non_followers.txt`.

```
python insta_tool.py unfollow --non-followers --dry-run
python insta_tool.py unfollow --non-followers
python insta_tool.py unfollow --count 50
python insta_tool.py unfollow --all
```
Bulk unfollow. Always try `--dry-run` first — it prints who would be
unfollowed without touching anything. `--non-followers --count 30` combos
work too.

```
python insta_tool.py follow --file targets.txt --count 30
python insta_tool.py follow --followers-of some_big_account --count 30
```
Bulk follow, either from a text file of usernames (one per line) or from
another account's follower list.

## Whitelist

Put usernames in `whitelist.txt` (one per line) and they will **never** be
unfollowed, even by `--all`. Set this up before your first big unfollow run.

## Safety pacing (why it's slow on purpose)

Instagram detects automation and hands out action blocks (or worse, bans)
for aggressive follow/unfollow activity. Note that automation like this is
against Instagram's Terms of Use — you run it at your own account's risk.
The tool protects you by default:

- random 30–75 s delay between actions, plus periodic 3–8 min breaks
- at most **35 actions/hour** and **120 actions/day** (tracked across runs
  in `state.json`, so restarting doesn't reset the caps)
- stops instantly and saves progress if Instagram pushes back
  (`FeedbackRequired` / rate limit) — wait 24 h before resuming
- progress is remembered, so you can Ctrl+C anytime and rerun the same
  command to resume where it left off

At default pacing, unfollowing ~1000 accounts takes about 8–9 days of daily
runs. You can tune `--min-delay`, `--max-delay`, `--max-per-hour`,
`--max-per-day` — raising them raises your ban risk. For a new or
previously flagged account, go *lower*, not higher.

## Files it creates

| File | What it is | Safe to delete? |
|---|---|---|
| `session.json` | your login session — **treat like a password** | yes (forces re-login) |
| `config.json` | just your username | yes |
| `state.json` | action history + progress (rate caps, resume) | deleting resets caps — don't |
| `whitelist.txt` | accounts never to unfollow | keep |
| `data\` | cached/exported follower lists | yes |
