"""Builds prices.json: the last IEX trade per US stock and fund, from IEX's free historical data (T+1).

Data provided for free by IEX. By accessing or using IEX Historical Data, you agree to the
IEX Historical Data Terms of Use: https://www.iex.io/legal/hist-data-terms
"""
import datetime as dt, json, os, re, subprocess, sys, urllib.request

UA = "Haverhill Financial Research research@haverhillfinancialresearch.com"
OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
KEEP = 7  # days a price is kept when a stock did not trade on IEX


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def tidy(s):
    s = re.sub(r"\s*/[A-Za-z ]{2,}/?\s*$", "", " ".join(s.split()))
    return s.title() if s.isupper() and len(s) > 5 else s


def build(day, lines, old, names):
    """Merges one day of trades with recent earlier prices: {ticker: [price, name, date if older than `day`]}."""
    p = {}
    cut = (dt.date.fromisoformat(day) - dt.timedelta(days=KEEP)).isoformat()
    for t, r in old.get("p", {}).items():
        d = r[2] if len(r) > 2 else old["date"]
        if cut <= d < day:
            p[t] = [r[0], names.get(t, r[1]), d]
    for line in lines:
        t, px = line.split()
        if re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", t) and not re.fullmatch(r"Z[VWX]ZZT|ZTEST.*|ZTST.*|ZEXIT|ZIEXT|ZXIET|CBO|CBX", t):
            p[t] = [round(float(px), 4 if float(px) < 1 else 2), names.get(t, "")]
    return {"date": day, "p": dict(sorted(p.items()))}


def main():
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "prices.json")
    old = json.load(open(path)) if os.path.exists(path) else {}
    today = dt.datetime.now(dt.timezone.utc).date()
    for n in range(0, 8):
        day = (today - dt.timedelta(days=n)).isoformat()
        if day <= old.get("date", ""):
            print("already have the latest day:", old["date"])
            return
        try:
            files = json.loads(get("https://iextrading.com/api/1.0/hist?date=" + day.replace("-", "")))
        except Exception as e:
            print(day, "no file:", e)
            continue
        files = [f for f in files if isinstance(f, dict) and f.get("feed") == "TOPS"] if isinstance(files, list) else []
        if files:
            break
        print(day, "no file")
    else:
        sys.exit("No IEX file in the last week.")
    f = files[-1]
    print(day, f.get("feed"), f.get("version"), round(int(f.get("size", 0)) / 1e9, 2), "GB")
    if not f["link"].startswith(("https://www.googleapis.com/", "https://storage.googleapis.com/", "https://iextrading.com/")):
        sys.exit("Unexpected download address: " + f["link"][:80])
    run = subprocess.run(["bash", "-c", 'set -o pipefail; curl -sSfL "$1" | gzip -dc | ./last_trades', "-", f["link"]],
                         stdout=subprocess.PIPE, text=True, check=True)
    names = {}
    for v in json.loads(get("https://www.sec.gov/files/company_tickers.json")).values():
        names[v["ticker"].replace("-", ".")] = tidy(v["title"])
    new = build(day, run.stdout.splitlines(), old, names)
    fresh = sum(len(r) == 2 for r in new["p"].values())
    if fresh < 3000:
        sys.exit(f"Only {fresh} prices; keeping the previous file.")
    with open(path, "w") as o:
        json.dump(new, o, separators=(",", ":"), ensure_ascii=False)
    print("prices", len(new["p"]), "from this day", fresh, {t: new["p"].get(t) for t in ("AAPL", "NVDA", "NEE", "SPY", "BRK.B")})


if __name__ == "__main__":
    main()
