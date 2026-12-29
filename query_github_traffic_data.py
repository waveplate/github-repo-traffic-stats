import csv
import json
import os
from datetime import datetime, timedelta, timezone
import requests

BASE_URL = "https://api.github.com"
GITHUB_TOKEN = os.getenv("GH_TOKEN")
headers = {
    "Authorization": f"token {GITHUB_TOKEN}",
    "Accept": "application/vnd.github.v3+json",
}

HOURLY_WINDOWS = (24, 48, 72)
DAILY_WINDOWS = (7, 14, 30, 365)


def get_github_data(endpoint):
    response = requests.get(f"{BASE_URL}{endpoint}", headers=headers, timeout=30)
    response.raise_for_status()
    return response.json()


def upsert_csv(filename, updates_by_date, fieldnames):
    if not updates_by_date:
        return

    rows_by_date = {}
    if os.path.isfile(filename):
        with open(filename, "r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                date_key = row.get("date")
                if date_key:
                    rows_by_date[date_key] = row

    rows_by_date.update(updates_by_date)

    os.makedirs(os.path.dirname(filename), exist_ok=True)
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for date_key in sorted(rows_by_date.keys()):
            writer.writerow({field: rows_by_date[date_key].get(field, "") for field in fieldnames})


def save_views_clones_data(data, filename):
    updates = {}
    for item in data:
        item_date = item["timestamp"][:10]
        updates[item_date] = {
            "date": item_date,
            "count": item["count"],
            "uniques": item["uniques"],
        }
    upsert_csv(filename, updates, ["date", "count", "uniques"])


def save_referrers_paths_data(data, filename, data_type):
    if not data:
        return

    today = datetime.now(timezone.utc).date().strftime("%Y-%m-%d")
    csv_data = {"date": today}
    fieldnames = ["date"]

    padded_data = data[:10] + [{"path": "", "referrer": "", "count": "", "uniques": ""}] * (10 - len(data))

    for i, item in enumerate(padded_data, 1):
        key_col = f"{data_type}_{i}"
        count_col = f"{data_type}_{i}_count"
        uniques_col = f"{data_type}_{i}_uniques"
        fieldnames.extend([key_col, count_col, uniques_col])
        csv_data[key_col] = item["path"] if data_type == "path" else item["referrer"]
        csv_data[count_col] = item["count"]
        csv_data[uniques_col] = item["uniques"]

    upsert_csv(filename, {today: csv_data}, fieldnames)


def get_user_public_repos(username):
    repos = []
    page = 1
    while True:
        response = get_github_data(f"/users/{username}/repos?type=owner&per_page=100&page={page}")
        if not response:
            break
        repos.extend([repo["name"] for repo in response if not repo.get("private", False)])
        if len(response) < 100:
            break
        page += 1
    return sorted(repos)


def read_metric_csv(filepath):
    rows = []
    if not os.path.isfile(filepath):
        return rows
    with open(filepath, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            date_str = (row.get("date") or "").strip()
            if not date_str:
                continue
            try:
                row_date = datetime.strptime(date_str, "%Y-%m-%d").date()
                count = int(row.get("count") or 0)
                uniques = int(row.get("uniques") or 0)
            except ValueError:
                continue
            rows.append((row_date, count, uniques))
    return rows


def parse_iso_utc(ts_str):
    return datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def update_hourly_snapshots(current_totals, now_utc, data_dir="data"):
    """Maintain piecewise-constant hourly snapshots for exact rolling 24/48/72h deltas."""
    snapshots_path = os.path.join(data_dir, "hourly_snapshots.json")
    snapshots = []
    if os.path.isfile(snapshots_path):
        try:
            with open(snapshots_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    snapshots = loaded
        except (OSError, json.JSONDecodeError):
            snapshots = []

    now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    should_append = not snapshots or snapshots[-1].get("totals") != current_totals
    if should_append:
        snapshots.append({"timestamp": now_iso, "totals": current_totals})

    # Keep all snapshots within the max hourly window plus the single latest baseline <= cutoff
    max_window_cutoff = now_utc - timedelta(hours=max(HOURLY_WINDOWS))
    older = []
    recent = []
    for snap in snapshots:
        try:
            snap_ts = parse_iso_utc(snap["timestamp"])
        except (KeyError, ValueError):
            continue
        if snap_ts <= max_window_cutoff:
            older.append((snap_ts, snap))
        else:
            recent.append((snap_ts, snap))

    older.sort(key=lambda x: x[0])
    recent.sort(key=lambda x: x[0])
    pruned = ([older[-1][1]] if older else []) + [s for _, s in recent]

    if should_append or len(pruned) != len(snapshots):
        os.makedirs(data_dir, exist_ok=True)
        with open(snapshots_path, "w", encoding="utf-8") as f:
            json.dump(pruned, f, separators=(",", ":"))
            f.write("\n")

    return pruned


def find_baseline_snapshot(snapshots, target_utc):
    """Return the latest snapshot with timestamp <= target_utc, or None if history is too short."""
    baseline = None
    baseline_ts = None
    for snap in snapshots:
        try:
            snap_ts = parse_iso_utc(snap["timestamp"])
        except (KeyError, ValueError):
            continue
        if snap_ts <= target_utc and (baseline_ts is None or snap_ts > baseline_ts):
            baseline = snap
            baseline_ts = snap_ts
    return baseline


def build_summary(owner, data_dir="data"):
    now_utc = datetime.now(timezone.utc)
    today = now_utc.date()
    views_dir = os.path.join(data_dir, "github_views")
    clones_dir = os.path.join(data_dir, "github_clones")

    repo_names = set()
    for d in (views_dir, clones_dir):
        if os.path.isdir(d):
            for fname in os.listdir(d):
                if fname.endswith(".csv"):
                    repo_names.add(fname[:-4])

    sorted_repos = sorted(repo_names, key=str.lower)
    repo_rows = {}
    today_has_traffic = False

    for repo in sorted_repos:
        views_rows = read_metric_csv(os.path.join(views_dir, f"{repo}.csv"))
        clones_rows = read_metric_csv(os.path.join(clones_dir, f"{repo}.csv"))
        repo_rows[repo] = (views_rows, clones_rows)
        for rows in (views_rows, clones_rows):
            for row_date, count, uniques in rows:
                if row_date == today and (count > 0 or uniques > 0):
                    today_has_traffic = True

    def aggregate(rows, min_date=None):
        total_count = 0
        total_uniques = 0
        for row_date, count, uniques in rows:
            if min_date is None or row_date >= min_date:
                total_count += count
                total_uniques += uniques
        return total_count, total_uniques

    # Compute cumulative all-time totals per repo for hourly snapshot tracking
    current_totals = {}
    for repo in sorted_repos:
        views_rows, clones_rows = repo_rows[repo]
        v_tot, v_uni = aggregate(views_rows)
        c_tot, c_uni = aggregate(clones_rows)
        current_totals[repo] = {
            "views": v_tot,
            "unique_views": v_uni,
            "clones": c_tot,
            "unique_clones": c_uni,
        }

    snapshots = update_hourly_snapshots(current_totals, now_utc, data_dir=data_dir)

    # Determine whether each hourly window has enough snapshot history or falls back to daily buckets
    hourly_baselines = {}
    window_modes = {}
    anchor_date = today if today_has_traffic else (today - timedelta(days=1))
    for hours in HOURLY_WINDOWS:
        key = f"{hours}h"
        baseline = find_baseline_snapshot(snapshots, now_utc - timedelta(hours=hours))
        hourly_baselines[key] = baseline
        window_modes[key] = "hourly" if baseline is not None else "daily"

    daily_cutoffs = {str(days): today - timedelta(days=days - 1) for days in DAILY_WINDOWS}
    repos_summary = []

    for repo in sorted_repos:
        views_rows, clones_rows = repo_rows[repo]
        entry = {
            "name": repo,
            "total": current_totals[repo],
        }

        for hours in HOURLY_WINDOWS:
            key = f"{hours}h"
            baseline = hourly_baselines[key]
            if baseline is not None:
                prev = baseline.get("totals", {}).get(
                    repo, {"views": 0, "unique_views": 0, "clones": 0, "unique_clones": 0}
                )
                cur = current_totals[repo]
                entry[key] = {
                    "views": max(0, cur["views"] - prev.get("views", 0)),
                    "unique_views": max(0, cur["unique_views"] - prev.get("unique_views", 0)),
                    "clones": max(0, cur["clones"] - prev.get("clones", 0)),
                    "unique_clones": max(0, cur["unique_clones"] - prev.get("unique_clones", 0)),
                }
            else:
                days = hours // 24
                cutoff = anchor_date - timedelta(days=days - 1)
                v_tot, v_uni = aggregate(views_rows, cutoff)
                c_tot, c_uni = aggregate(clones_rows, cutoff)
                entry[key] = {
                    "views": v_tot,
                    "unique_views": v_uni,
                    "clones": c_tot,
                    "unique_clones": c_uni,
                }

        for key, cutoff in daily_cutoffs.items():
            v_tot, v_uni = aggregate(views_rows, cutoff)
            c_tot, c_uni = aggregate(clones_rows, cutoff)
            entry[key] = {
                "views": v_tot,
                "unique_views": v_uni,
                "clones": c_tot,
                "unique_clones": c_uni,
            }

        repos_summary.append(entry)

    repos_summary.sort(
        key=lambda r: (
            -r["total"]["views"],
            -r["total"]["clones"],
            r["name"].lower(),
        )
    )

    os.makedirs(data_dir, exist_ok=True)
    summary_path = os.path.join(data_dir, "summary.json")

    generated_at = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    if os.path.isfile(summary_path):
        try:
            with open(summary_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if (
                existing.get("owner") == owner
                and existing.get("window_modes") == window_modes
                and existing.get("repos") == repos_summary
            ):
                generated_at = existing.get("generated_at", generated_at)
        except (OSError, json.JSONDecodeError):
            pass

    summary = {
        "generated_at": generated_at,
        "owner": owner,
        "window_modes": window_modes,
        "repos": repos_summary,
    }

    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")
    print(f"Wrote {summary_path} with {len(repos_summary)} repositories (window_modes={window_modes})")


def main():
    if not GITHUB_TOKEN:
        raise RuntimeError("GH_TOKEN environment variable is not set")

    with open("github_username.txt", "r", encoding="utf-8") as file:
        owner = file.read().strip()

    repos = get_user_public_repos(owner)
    print(f"Found {len(repos)} public repositories for {owner}")

    for repo in repos:
        print(f"Processing repository: {repo}")
        try:
            # Get and save views data
            views_data = get_github_data(f"/repos/{owner}/{repo}/traffic/views")
            save_views_clones_data(views_data.get("views", []), f"data/github_views/{repo}.csv")

            # Get and save clones data
            clones_data = get_github_data(f"/repos/{owner}/{repo}/traffic/clones")
            save_views_clones_data(clones_data.get("clones", []), f"data/github_clones/{repo}.csv")

            # Get and save popular paths data
            paths_data = get_github_data(f"/repos/{owner}/{repo}/traffic/popular/paths")
            save_referrers_paths_data(paths_data, f"data/github_paths/{repo}.csv", "path")

            # Get and save referrers data
            referrers_data = get_github_data(f"/repos/{owner}/{repo}/traffic/popular/referrers")
            save_referrers_paths_data(referrers_data, f"data/github_referrers/{repo}.csv", "ref")

        except requests.exceptions.HTTPError as e:
            print(f"Error processing {repo}: {e}")
            continue

    build_summary(owner)


if __name__ == "__main__":
    main()
