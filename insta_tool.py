#!/usr/bin/env python3

"""Instagram Bulk follow/unfollow tool.

Manages your OWN account: bulk-unfollow  (everyone, a set number, or only 
people who do not follow you back) and bulk-follow from a list of targets.

Built-in safety pacing: random human-like-delays, hourly and dailyaction 
caps that persist across runs, periodic long breaks and an immediate stop
if instagram pushes back (action block/rate limit).


Your password is never stored . You type it once; a session file(session.json) 
keeps you logged in for future runs. You can delete the session file to log out.

Usage:
    python insta_tool.py login
    python insta_tool.py stats
    python insta_tool.py unfollow --non-followers --dry-run
    python insta_tool.py unfollow --count 25
    python insta_tool.py unfollow --all
    python insta_tool.py follow --followers-of some_account --count 50
    python insta_tool.py follow --file targets.txt --count 100
"""

import argparse
import json
import random
import sys
import os
import time
from datetime import datetime, timedelta
from getpass import getpass
from pathlib import Path
from unittest.mock import DEFAULT

from instagrapi import Client
from instagrapi.exceptions import (
    ChallengeRequired,
    ClientError,
    FeedbackRequired,
    LoginRequired,
    UserNotFound,
    TwoFactorRequired,
    RateLimitError,
    PleaseWaitFewMinutes
)

try:
    from dotenv import load_dotenv
except ImportError:  #  .env support is optional
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CONFIG_FILE = DATA_DIR / "config.json"
SESSION_FILE = DATA_DIR / "session.json"
WHITELIST_FILE = DATA_DIR / "whitelist.txt"
STATE_FILE = DATA_DIR / "state.json"
FOLLOWING_CACHE = DATA_DIR / "following_cache.json"
CACHE_TTL_HOURS = 720  # Cache following list for 24 hours

#Safety defaults. Instagram's practical ceiling is around 40actions/hour and 500 actions/day. We will use lower limits to be safe.
#staying well under it is what keeps the action safe and avoids blocks. You can override these in config.json or via command line args.
DEFAULT_MIN_DELAY = 45 # Minimum delay between actions in seconds
DEFAULT_MAX_DELAY = 120 # Maximum delay between actions in seconds
DEFAULT_MAX_PER_HOUR = 40
DEFAULT_MAX_PER_DAY = 150
BREAK_EVERY_MIN = 20  #take a long break every 20-30 actions.
BREAK_EVERY_MAX = 35
BREAK_SECONDS_MIN = 150
BREAK_SECONDS_MAX = 300


#---------------------------------------------------- STORAGE AND STATE MANAGEMENT ----------------------------------------------------#

def load_json(path, default=None):
    if default is None:
        default = {}
    path = Path(path)
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:
        return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4), encoding="utf-8")


def load_state():
    return load_json(STATE_FILE, {"actions": [], "unfollowed": [], "followed":[]})


def load_whitelist():
    if not WHITELIST_FILE.exists():
        WHITELIST_FILE.write_text(
            "# Accounts  that must NEVER be unfollowed - one username per line. \n"
            "Lines starting with # are ignored.\n",
            encoding="utf-8",
        )
        return set()
    names = set()
    for line in WHITELIST_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.add(line)
    return names


#--------------------------------------PACING AND RATE LIMIT MANAGEMENT --------------------------------------#

def prune_actions(state):
    cutoff = time.time() -86400
    state["actions"] = [t for t in state["actions"] if t > cutoff]


def wait_for_slot(state, max_per_hour, max_per_day):
    """Sleep until an action is allowed. Returns False if the daily cap is hit."""
    prune_actions(state)
    now = time.time()
    day = state["actions"]
    if len(day) >= max_per_day:
        resume = datetime.fromtimestamp(day[0] + 86400)
        print(f"\nDaily cap of {max_per_day} actions reached.")
        print(f"Run the same command again after {resume:%Y-%m-%d-%H-%M} to continue.")
        return False
    hour = [t for t in day if t > now - 3600]
    if len(hour) >= max_per_hour:
        wake = hour[0] + 3600
        mins = max(1, int((wake - now) / 60 + 1))
        print(f" Hourly cap of {max_per_hour} reached - pausing {mins} min "
              f"(resumes {datetime.fromtimestamp(wake):%H:%M})...")
        time.sleep(max(60, wake - now + 5))  #sleep at least 1 min, plus a few seconds buffer
    return True


def human_delay(min_delay, max_delay):
    d = random.uniform(min_delay, max_delay)
    print(f"waiting {int(d)}s...")
    time.sleep(d)


class BreakTimer: 
    def __init__(self):
        self.next_break = random.randint(BREAK_EVERY_MIN, BREAK_EVERY_MAX)
        self.done = 0

    def tick(self):
        self.done += 1
        if self.done >= self.next_break:
            self.done = 0
            self.next_break = random.randint(BREAK_EVERY_MIN, BREAK_EVERY_MAX)
            secs = random.randint(BREAK_SECONDS_MIN, BREAK_SECONDS_MAX)
            print(f"  --taking a {secs // 60} min break to look human --")
            time.sleep(secs)


# --------------------------------------INSTAGRAM LOGIN AND SESSION MANAGEMENT --------------------------------------#

def get_client():
    if load_dotenv:
        load_dotenv(BASE_DIR / ".env", override=True)
    env_user = os.getenv("IG_USERNAME", "").strip().lstrip("@")
    env_pass = os.getenv("IG_PASSWORD", "").strip()

    config = load_json(CONFIG_FILE, {})
    username = env_user or config.get("username")
    if not username:
        username = input("instagram username: ").strip().lstrip("@")
    if config.get("username") != username:
        config["username"] = username
        save_json(CONFIG_FILE, config)

    cl = Client()
    cl.delay_range = [1, 3] #small delay on every internal request to avoid triggering instagram's anti-bot detection.

    if SESSION_FILE.exists():
        try:
            cl.load_settings(SESSION_FILE)
            cl.account_info() # test if session is still valid.
            return cl
        except Loginrequired:
            print("Session expired, logging in again.")
        except ( ClientError, Exception) as e:
            print(f"Saved Session Unusable ({type(e).__name__}) - logging in again.")

    password = env_pass or getpass(
        f"Password for @{username} (typed here only, never stored): ")
    try:
        cl.login(username, password)
    except TwoFactorRequired:
        code = input("Two-factor code(from your authenticator app/ SMS): ").strip()
        cl.login(username, password, verification_code=code)
    except ChallengeRequired:
        print("\nInstagram raised a security challenge for this login,")
        print("open the Instagram App, approve the 'It was me' / login prompt,")
        print("Then run this command again.")
        sys.exit(1)

    cl.dump_settings(SESSION_FILE)
    print(f"LOGGED IN AS @{username}. Session saved to {SESSION_FILE.name}.")
    return cl


#------------------------------------DATA FETCH AND CACHE------------------------------------#

def fetch_following(cl,refresh=False):
    """Return {user-id(str): username} for everyone you follow, cached on disk"""
    cache = load_json(FOLLOWING_CACHE, None)
    if cache and not refresh:
        age = time.time() - cache.get("fetched_at", 0)
        if age < CACHE_TTL_HOURS * 3600:
           print(f"Using cached following list ({int(age // 60)} min old; "
                 f"Use --refresh to refetch).")
           return dict(cache["users"])

    print("Fetching your Full following list from Instagram(can take a few "
      "minutes for large accounts) ...")
    following = cl.user_following(cl.user_id, amount=0)
    users = {str(uid): u.username for uid , u in following.items()}
    save_json(FOLLOWING_CACHE, {"fetched_at": time.time(), "users": users})
    print(f"You are following {len(users)} accounts.")
    return users


def fetch_followers(cl):
    print("Fetching your followers list (can take a few minutes)...")
    followers = cl.user_followers(cl.user_id, amount=0)
    return {str(uid): u.username for uid, u in followers.items()}


def drop_from_cache(user_id):
    cache = load_json(FOLLOWING_CACHE, None)
    if cache and user_id in cache.get("users", {}):
         del cache["users"][user_id]
         save_json(FOLLOWING_CACHE, cache)


#----------------------------------------ACTIONS-------------------------------------#

def abort_block(kind, state):
    print("\n" + "=" * 60)
    print(f"STOPPED: Instagram pushed back ({kind}).")
    print("This is a soft action-block / rate limit.PROGRESS IS SAVED.")
    print("DO NOT RETRY NOW.WAIT AT LEAST 24HOURS, USE THE APP NORMALLY.")
    print("Browse, like a couple of posts), then resume the same command.")
    print("=" * 60)
    save_json(STATE_FILE, state)


def run_unfollow(cl, args):
    if not (args.all or args.non_followers or args.count):
        print("Choose what to unfollow: --all, --count N, or --non-followers")
        sys.exit(1)
    state = load_state()
    whitelist = load_whitelist()
    following = fetch_following(cl, refresh=args.refresh)

    if args.non_followers:
        followers = fetch_followers(cl)
        targets = {uid: name for uid, name in following.items() if uid not in followers}
        print(f"{len(targets)} ACCOUNTS YOU FOLLOW DO NOT FOLLOW YOU BACK.")
    else:
        targets = dict(following)

    already = set(state["unfollowed"])
    parked = set(state.get("error_skipped", []))
    if parked:
        print(f"Skipping {len(parked)} accoun(s) parked after previous errors "
              f"(likely deactivated - see error_skipped in state_json). ")
    queue = [(uid, name) for uid, name in targets.items()
             if uid not in already and uid not in parked
             and name.lower() not in whitelist]
    skipped_wl = sum(1 for name in targets.values() if name.lower() in whitelist)
    if skipped_wl:
         print(f"skipping {skipped_wl} whitelisted account(s).")

    if args.all or args.non_followers:
        limit = args.count or len(queue)
    else:
        limit = args.count
    queue = queue[:limit]

    if not queue:
        print("NOTHING TO DO - NO MATCHING ACCOUNTS TO UNFOLLOW.")
        return

    est_hours = len(queue) * (args.min_delay + args.max_delay) / 2 / 3600
    print(
        f"\nWill unfollow {len(queue)} account(s). "
        f"Rough time at safe pacing : {est_hours:.1f}h of runtime "
        f"(caps: {args.max_per_hour}/hour, {args.max_per_day}/day)."
    )

    if args.dry_run:
        print("\nDRY RUN - nothing will actually be unfollowed.")
        for _, name in queue[:50]:
            print(f"  would unfollow @{name}")
        if len(queue) > 50:
            print(f"  ...and {len(queue) - 50} more")
        return

    breaks = BreakTimer()
    errors_in_a_row = 0
    done = 0
    try:

        for uid, name in queue:
            if not wait_for_slot(state, args.max_per_hour, args.max_per_day):
                break
            try:
                cl.user_unfollow(int(uid))
            except (FeedbackRequired, PleaseWaitFewMinutes, RateLimitError) as e:
                abort_block(type(e).__name__, state)
                return
            except LoginRequired:
                print("\nSTOPPED: INSTAGRAM invalidated the login session.")
                print("This usually accompanies an automation warning.")
                print("PROGRESS IS SAVED. WAIT AT LEAST 48H.")
                print("Use the app normally from your phone, then run the same cell(It will log in again).")
                save_json(STATE_FILE, state)
                return
            except UserNotFound:
                print(f" @{name}: account gone, skipping")
                state["unfollowed"].append(uid)
                drop_from_cache(uid)
                continue
            except ClientError as e:
                errors_in_a_row += 1
                print(f" @{name}: error ({e}), skipping permanently")
                state.setdefault("error-skipped", []).append(uid)
                save_json(STATE_FILE, state)
                if errors_in_a_row >= 3:
                    abort_block("3 consecutive errors", state)
                    return
                time.sleep(90)
                continue
            errors_in_a_row = 0
            done += 1
            state["actions"].append(time.time())
            state["unfollowed"].append(uid)
            save_json(STATE_FILE, state)
            drop_from_cache(uid)
            print(f"[{done}/{len(queue)}] unfollowed @{name}")
            if done < len(queue):
                breaks.tick()
                human_delay(args.min_delay, args.max_delay)
    except KeyboardInterrupt:
        print("\nInterrupted - progress saved.Run the same command to resume.")
    finally:
        save_json(STATE_FILE, state)
    print(f"\nDone: {done} account(s) unfollowed this run.")    #continuing on the 20th of December.


def run_follow(cl, args):
    state = load_state()
    following = fetch_following(cl, refresh=args.refresh)
    already_followed = set(state["followed"])

    #Build the target queue: (user_id or None, username)
    queue = []
    if args.file:
        path = Path(args.file)
        if not path.exists():
            print(f"FILE NOT FOUND: {path}")
            sys.exit(1)
        for line in path.read_text(encoding="utf-8").splitlines():
            name = line.strip().lstrip("@").lower()
            if name and not name.startswith("#"):
                queue.append((None, name))
    elif args.followers_of:
        target = args.followers_of.strip().lstrip("@")
        print(f"Fetching Followers of @{target}...")
        try:
            target_id = cl.user_id_from_username(target)
            amount = (args.count or 50) * 2 #FETCH EXTRA TO COVER SKIPS.
            found = cl.user_followers(target_id, amount=amount)
        except (UserNotFound, ClientError) as e:
            print(f"COULD NOT FETCH FOLLOWERS OF @{target}: {e}")
            sys.exit(1)
        queue = [(str(uid), u.username) for uid, u in found.items()]
    else:
        print("PROVIDE TARGETS: --file usernames.txt or --followers-of account")
        sys.exit

    my_names = {n.lower() for n in following.values()}
    queue = [(uid, name) for uid, name in queue
             if name.lower() not in my_names
             and (uid is None or uid not in already_followed)]
    if args.count:
        queue = queue[:args.count * 2] #BUFFER FOR RESOLUTION FAILURES.

    if not queue:
        print("NOTHING TO DO - ALL TARGETS ARE ALREADY FOLLOWED.")
        return
    goal = args.count or len(queue)
    print(f"\nWill follow up to {goal} account(s)"
          f"(caps: {args.max_per_hour}/hour, {args.max_per_day}/day).")

    if args.dry_run:
        print("\nDRY RUN - nothing will actually be followed:")
        for _, name in queue[:50]:
            print(f" would follow @{name}")
        if len(queue) > 50:
            print(f"  ... and {len(queue) -50} more")
        return

    breaks = BreakTimer()
    errors_in_a_row = 0
    done = 0 
    try:
        for uid, name in queue:
            if done >= goal:
                break
            if not wait_for_slot(state, args.max_per_hour, args.max_per_day):
                break
            try:
                if uid is None:
                    uid = str(cl.user_id_from_username(name))
                    if uid in already_followed:
                        continue
                    cl.user_follow(int(uid))
            except (FeedbackRequired, PleaseWaitFewMinutes, RateLimitError) as e:
                abort_block(type(e).__name__, state)
                return
            except LoginRequired:
                print("\nSTOPPED: INSTAGRAM invalidated the login session.")
                print("This usually accompanies an automation warning.")
                print("PROGRESS IS SAVED. WAIT AT LEAST 48H.")
                print("Use the app normally from your phone, then run the same cell(It will log in again).")
                save_json(STATE_FILE, state)
                return
            except UserNotFound:
                print(f"  @{name}: no such account, skipping")
                continue
            except ClientError as e:
                errors_in_a_row += 1
                print(f"  @{name}: error ({e}), skipping")
                if errors_in_a_row >= 3:
                    abort_block("3 Consecutive errors", state)
                    return
                time.sleep(90)
                continue
            errors_in_a_row = 0
            done += 1
            state["actions"].append(time.time())
            state["followed"].append(uid)
            already_followed.add(uid)
            save_json(STATE_FILE, state)
            print(f"[{done}/{goal}] followed @{name}")
            if done < goal:
                breaks.tick()
                human_delay(args.min_delay, args.max_delay)
    except KeyboardInterrupt:
        print("\nInterrupted - progress saved. run the same command to resume,")
    finally:
        save_json(STATE_FILE, state)
    print(f"\nDone: {done} accounts followed this run.")


def run_stats(cl, args):
    following = fetch_following(cl, refresh=args.refresh)
    followers = fetch_followers(cl)
    non_followers = {uid: n for uid, n in following.items() if uid not in followers}
    fans = {uid: n for uid, n in followers.items() if uid not in following}

    DATA_DIR.mkdir(exist_ok=True)
    (DATA_DIR / "following.txt").write_text(
        "\n".join(sorted(following.values())), encoding="utf-8")
    (DATA_DIR / "followers.txt").write_text(
        "\n".join(sorted(followers.values())), encoding="utf-8")
    (DATA_DIR / "non_followers.txt").write_text(
        "\n".join(sorted(non_followers.values())), encoding="utf-8")

    print()
    print(f"  Following:                  {len(following)}")
    print(f"  Followers:                  {len(followers)}")
    print(f"  Not following you back:     {len(non_followers)}")
    print(f"  Follow you, not followed:   {len(fans)}")
    print()
    print(f"Full lists saved to {DATA_DIR.name}\\following.txt, followers.txt, "
          f"non_followers.txt")

    state = load_state()
    prune_actions(state)
    now = time.time()
    hour = sum(1 for t in state["actions"] if t > now - 3600)
    print(f"\nActions used: {hour} in the last hour, "
          f"{len(state['actions'])} in the last 24h.")


#------------------------------------------------------CLI-----------------------------------------------#

def add_pacing_args(p):
    p.add_argument("--min-delay", type=int, default=DEFAULT_MIN_DELAY,
                    help=f"min seconds between actions (default {DEFAULT_MIN_DELAY})")
    p.add_argument("--max-delay", type=int, default=DEFAULT_MAX_DELAY,
                   help=f"max seconds between actions (default {DEFAULT_MAX_DELAY})")
    p.add_argument("--max-per-hour", type=int, default=DEFAULT_MAX_PER_HOUR,
                   help=f"hourly action cap (default {DEFAULT_MAX_PER_HOUR})")
    p.add_argument("--max-per-day", type=int, default=DEFAULT_MAX_PER_DAY,
                   help=f"daily action cap (default {DEFAULT_MAX_PER_DAY})")
    p.add_argument("--dry-run", action="store_true",
                   help="show what would happen without doing it")
    p.add_argument("--refresh", action="store_true",
                   help="refetch the following list instead of using the cache")


def main():
    parser = argparse.ArgumentParser(
        description="Bulk follow/unfollow manager for your own Instagram account.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="log in and save the session")
    sub.add_parser("logout", help="delete the saved session")

    p_stats = sub.add_parser("stats", help="show follower/following stats")
    p_stats.add_argument("--refresh", action="store_true")

    p_unf = sub.add_parser("unfollow", help="bulk unfollow")
    group = p_unf.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="unfollow everyone")
    group.add_argument("--non-followers", action="store_true",
                       help="unfollow only people who don't follow back")
    p_unf.add_argument("--count", type=int, metavar="N",
                       help="unfollow at most N accounts")
    add_pacing_args(p_unf)

    p_fol = sub.add_parser("follow", help="bulk follow")
    p_fol.add_argument("--file", help="text file with usernames, one per line")
    p_fol.add_argument("--followers-of", metavar="ACCOUNT",
                       help="follow the followers of this account")
    p_fol.add_argument("--count", type=int, metavar="N", help="how many to follow")
    add_pacing_args(p_fol)

    args = parser.parse_args()

    if args.command == "logout":
        SESSION_FILE.unlink(missing_ok=True)
        print("Session deleted. You will be asked to log in next time.")
        return

    cl = get_client()
    if args.command == "login":
        info = cl.account_info()
        print(f"Session OK - logged in as @{info.username}.")
    elif args.command == "stats":
        run_stats(cl, args)
    elif args.command == "unfollow":
        run_unfollow(cl, args)
    elif args.command == "follow":
        run_follow(cl, args)


if __name__ == "__main__":
    main()


#-----------------------------------END OF SCRIPT----------------------------------#FINISHED DEBUGGING AT 2143HRS. MORE ADDITIONS TO COME.
     
    
    
    
    

                



    
                
                                            




    
        


         
                

    



 
    
