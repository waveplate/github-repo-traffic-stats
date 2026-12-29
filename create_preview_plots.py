import json
import os
from datetime import datetime, timedelta, timezone

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.dates import DateFormatter
from matplotlib.ticker import MaxNLocator
import pandas as pd


def create_plot(df, title, filename):
    end_date = datetime.now(timezone.utc).date()
    start_date = end_date - timedelta(days=29)

    date_range = pd.date_range(start=start_date, end=end_date, freq="D")
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df_full = df[["count", "uniques"]].reindex(date_range, fill_value=0).fillna(0)

    total_views = int(df_full["count"].sum())
    total_uniques = int(df_full["uniques"].sum())

    plt.figure(figsize=(12, 6))
    plt.plot(df_full.index, df_full["count"], label="Views", color="blue")
    plt.plot(df_full.index, df_full["uniques"], label="Unique Visitors", color="red")

    plt.title(f"{title} (Last 30 Days: {total_views} Views, {total_uniques} Unique Visitors)")
    plt.xlabel("Date")
    plt.ylabel("Count")
    plt.legend()
    plt.gca().xaxis.set_major_formatter(DateFormatter("%Y-%m-%d"))
    plt.gcf().autofmt_xdate()
    plt.gca().yaxis.set_major_locator(MaxNLocator(integer=True))
    plt.grid(True, linestyle="--", alpha=0.7)
    plt.savefig(filename, dpi=100, bbox_inches="tight", format="webp")
    plt.close()

    return total_views, total_uniques


def main():
    with open("github_username.txt", "r", encoding="utf-8") as file:
        owner = file.read().strip()

    data_dir = "data/github_views"
    plots_dir = "preview_plots"
    os.makedirs(plots_dir, exist_ok=True)

    repos_summary = []
    generated_files = set()

    if os.path.isdir(data_dir):
        for filename in sorted(os.listdir(data_dir)):
            if filename.endswith(".csv"):
                repo = filename[:-4]
                csv_path = os.path.join(data_dir, filename)
                views_df = pd.read_csv(csv_path, parse_dates=["date"])
                if views_df.empty:
                    continue
                views_df.set_index("date", inplace=True)

                plot_basename = f"{repo}.webp"
                plot_filename = os.path.join(plots_dir, plot_basename)
                total_views, total_uniques = create_plot(views_df, f"{owner}/{repo}", plot_filename)
                generated_files.add(plot_basename)
                repos_summary.append(
                    {
                        "name": repo,
                        "views_30d": total_views,
                        "uniques_30d": total_uniques,
                    }
                )
                print(f"Created plot for {owner}/{repo}")

    # Remove stale preview plots
    for existing in os.listdir(plots_dir):
        if existing.endswith(".webp") and existing not in generated_files:
            os.remove(os.path.join(plots_dir, existing))

    # Sort repos by 30-day views desc, uniques desc, name asc
    repos_summary.sort(key=lambda r: (-r["views_30d"], -r["uniques_30d"], r["name"].lower()))
    with open(os.path.join(plots_dir, "repos.json"), "w", encoding="utf-8") as f:
        json.dump(repos_summary, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    main()
