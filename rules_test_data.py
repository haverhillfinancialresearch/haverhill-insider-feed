"""Collects SEC filing dates and insider purchases for the First Light rules test.

Output: out/events.csv (8-K dates and items), out/insider.csv (open-market buys), out/companies.csv.
Companies are the S&P 500 members in the MIT-licensed price set at github.com/CNuge/kaggle-code.
Filings come from SEC EDGAR. Nothing here touches the live feed or the website.
"""
import collections, csv, datetime as dt, io, json, os, re, sys, time, urllib.error, urllib.request, zipfile

UA = "Haverhill Financial Research research@haverhillfinancialresearch.com"
PRICES = "https://raw.githubusercontent.com/CNuge/kaggle-code/master/stock_data/individual_stocks_5yr.zip"
SETS = "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{}q{}_form345.zip"
FIRST, LAST = "2012-01-01", "2018-03-31"
OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
last = [0.0]


def get(url, tries=4):
    for n in range(tries):
        time.sleep(max(0, last[0] + 0.15 - time.time()))
        last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except OSError as e:
            err = e
        time.sleep(5 * (n + 1))
    raise SystemExit(f"Could not read {url}: {err}")


def iso(s):
    s = (s or "").strip()
    for f in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return ""


def rows(z, name):
    hit = [n for n in z.namelist() if n.upper().endswith(name)]
    return csv.DictReader(io.TextIOWrapper(z.open(hit[0]), "utf-8", "replace"), delimiter="\t", quoting=csv.QUOTE_NONE)


def main():
    csv.field_size_limit(1 << 24)
    os.makedirs(OUT, exist_ok=True)
    z = zipfile.ZipFile(io.BytesIO(get(PRICES)))
    want = {re.sub(r"_data$", "", os.path.basename(n)[:-4]) for n in z.namelist() if n.endswith(".csv") and "MACOSX" not in n}
    want = {t for t in want if re.fullmatch(r"[A-Z.\-]{1,6}", t)}
    print("tickers", len(want))

    count, buys = collections.defaultdict(collections.Counter), []
    for y in range(2012, 2019):
        for q in range(1, 5):
            if (y, q) > (2018, 1):
                continue
            raw = get(SETS.format(y, q))
            if not raw:
                print("no insider set for", y, q)
                continue
            s = zipfile.ZipFile(io.BytesIO(raw))
            sub, role = {}, {}
            for r in rows(s, "SUBMISSION.TSV"):
                t = (r.get("ISSUERTRADINGSYMBOL") or "").strip().upper().replace("-", ".")
                if t in want:
                    sub[r["ACCESSION_NUMBER"]] = (t, int(r["ISSUERCIK"]), iso(r["FILING_DATE"]))
                    count[t][int(r["ISSUERCIK"])] += 1
            for r in rows(s, "REPORTINGOWNER.TSV"):
                if r["ACCESSION_NUMBER"] in sub:
                    role[r["ACCESSION_NUMBER"]] = r.get("RPTOWNER_RELATIONSHIP", "")
            n = 0
            for r in rows(s, "NONDERIV_TRANS.TSV"):
                a = r["ACCESSION_NUMBER"]
                if a in sub and r.get("TRANS_CODE") == "P":
                    try:
                        v = float(r["TRANS_SHARES"]) * float(r["TRANS_PRICEPERSHARE"])
                    except (TypeError, ValueError):
                        continue
                    buys.append((*sub[a], iso(r.get("TRANS_DATE")), role.get(a, ""), round(v)))
                    n += 1
            print(y, q, "filings", len(sub), "buys", n, flush=True)
    cik = {t: c.most_common(1)[0][0] for t, c in count.items()}
    print("matched companies", len(cik), "missing", sorted(want - set(cik)))

    events, comps = [], []
    for i, (t, c) in enumerate(sorted(cik.items())):
        raw = get(f"https://data.sec.gov/submissions/CIK{c:010d}.json")
        if not raw:
            print("no filings for", t)
            continue
        j = json.loads(raw)
        comps.append((t, c, j.get("sic", ""), j.get("sicDescription", "")))
        parts = [j["filings"]["recent"]]
        for f in j["filings"].get("files", []):
            if f["filingFrom"] <= LAST and f["filingTo"] >= FIRST:
                more = get("https://data.sec.gov/submissions/" + f["name"])
                if more:
                    parts.append(json.loads(more))
        for p in parts:
            for form, day, when, items in zip(p["form"], p["filingDate"], p["acceptanceDateTime"], p["items"]):
                if form == "8-K" and FIRST <= day <= LAST:
                    events.append((t, day, when, items))
        if i % 50 == 0:
            print(i, t, len(events), flush=True)
    for name, head, data in (("events", "ticker,filed,accepted,items", events), ("companies", "ticker,cik,sic,industry", comps),
                             ("insider", "ticker,cik,filed,traded,role,value", buys)):
        with open(os.path.join(OUT, name + ".csv"), "w", newline="") as o:
            w = csv.writer(o)
            w.writerow(head.split(","))
            w.writerows(sorted(data))
        print(name, len(data))
    if len(events) < 5000:
        sys.exit("Too few filings; something went wrong.")


if __name__ == "__main__":
    main()
