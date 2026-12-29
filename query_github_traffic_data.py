import csv
import os
from datetime import datetime, timezone
import requests

BASE_URL = "https://api.github.com"
GITHUB_TOKEN = os.getenv("GH_TOKEN")
headers = {
    "Authorization": f"token {GITHUB_TOKEN}",
    "Accept": "application/vnd.github.v3+json",
}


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


if __name__ == "__main__":
    main()
