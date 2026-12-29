"""Builds feed.json: insider buys and sells (Form 4), 8-K events and 13D/13G stakes from SEC EDGAR."""
import datetime as dt, gzip, html, json, os, re, sys, threading, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

UA = "Haverhill Financial Research research@haverhillfinancialresearch.com"
SEC = "https://www.sec.gov"
DAYS = 14
OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
_lock, _next = threading.Lock(), [0.0]


def get(url, tries=3):
    for n in range(tries):
        with _lock:  # stay under the SEC limit of 10 requests a second
            wait = max(0, _next[0] - time.time())
            _next[0] = max(time.time(), _next[0]) + 0.15
        time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=30) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                return b.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404 or n == tries - 1:
                raise
        except Exception:
            if n == tries - 1:
                raise
        time.sleep(2 * (n + 1))


def tidy(s):
    s = " ".join((s or "").split())
    return s.title() if s.isupper() and len(s) > 5 else s


def text(node, path):
    e = node.find(path) if node is not None else None
    return (e.text or "").strip() if e is not None else ""


def num(node, path):
    try:
        return float(text(node, path).replace(",", ""))
    except ValueError:
        return 0.0


def yes(s):
    return s.lower() in ("1", "true")


def parse_form4(txt, acc, filed, tickers):
    m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", txt, re.S)
    if not m:
        return []
    x = ET.fromstring(re.sub(r"&(?!#?\w+;)", "&amp;", m.group(0)))
    cik = text(x, "issuer/issuerCik").lstrip("0")
    if cik not in tickers:  # skips funds and companies without a listed ticker
        return []
    owners = x.findall("reportingOwner")
    if not owners:
        return []
    rel = owners[0].find("reportingOwnerRelationship")
    title = tidy(text(rel, "officerTitle"))
    if re.search(r"remark|footnote", title, re.I):
        title = ""
    role = title or ("Officer" if yes(text(rel, "isOfficer")) else "Director" if yes(text(rel, "isDirector"))
                     else "10% owner" if yes(text(rel, "isTenPercentOwner")) else "Insider")
    who = tidy(text(owners[0], "reportingOwnerId/rptOwnerName"))
    rows = []
    for code in "PS":
        t = [n for n in x.findall("nonDerivativeTable/nonDerivativeTransaction")
             if text(n, "transactionCoding/transactionCode") == code
             and num(n, "transactionAmounts/transactionShares/value") > 0
             and num(n, "transactionAmounts/transactionPricePerShare/value") > 0]
        if not t:
            continue
        sh = sum(num(n, "transactionAmounts/transactionShares/value") for n in t)
        val = sum(num(n, "transactionAmounts/transactionShares/value")
                  * num(n, "transactionAmounts/transactionPricePerShare/value") for n in t)
        # holdings are only comparable when every line is the same class held the same way
        kind = {(text(n, "securityTitle/value"), text(n, "ownershipNature/directOrIndirectOwnership/value"),
                 text(n, "ownershipNature/natureOfOwnership/value")) for n in t}
        after = t[-1].find("postTransactionAmounts/sharesOwnedFollowingTransaction/value")
        held = num(t[-1], "postTransactionAmounts/sharesOwnedFollowingTransaction/value") \
            if len(kind) == 1 and after is not None else -1
        day = max(text(n, "transactionDate/value")[:10] for n in t)
        rows.append([code, tickers[cik][0], tickers[cik][1], cik, who, role, round(sh), round(val / sh, 4),
                     round(held), day, filed, acc, 1 if yes(text(x, "aff10b5One")) else 0, len(owners)])
    return rows


def current(form):
    """Newest filings of one form type: (form, accession, filed, updated, items, [(name, cik, role)])."""
    out = {}
    for start in range(0, 2000, 100):
        page = get(f"{SEC}/cgi-bin/browse-edgar?action=getcurrent&type={form}&owner=include&count=100&start={start}&output=atom")
        entries = re.findall(r"<entry>(.*?)</entry>", page, re.S)
        for e in entries:
            t = re.search(r"<title>(.*?)</title>", e, re.S)
            a = re.search(r"accession-number=([\d-]+)", e)
            u = re.search(r"<updated>(.*?)</updated>", e)
            m = t and re.match(r"(.+?) - (.+) \((\d{10})\) \((.+?)\)\s*$", html.unescape(t.group(1)).strip())
            if not (a and m and u):
                continue
            s = html.unescape(e)
            f = re.search(r"Filed:</b>\s*([\d-]{10})", s)
            r = out.setdefault(a.group(1), [m.group(1), a.group(1), f.group(1) if f else u.group(1)[:10],
                                            u.group(1), re.findall(r"Item (\d\.\d\d)", s), []])
            r[5].append((m.group(2), m.group(3).lstrip("0"), m.group(4)))
        if len(entries) < 100:
            break
    return list(out.values())


def load(name, default):
    try:
        with open(os.path.join(OUT, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


HIGH_PRICED = {"BRK-A", "NVR", "SEB", "AZO", "BKNG", "MKL", "WTM", "FCNCA", "TPL"}


def clean(rows):
    """Drops likely filing errors, a person's matching same-day buy and sell, and trades reported very late."""
    def pair(r):
        return r[3], r[4], r[6], r[7], r[9]

    codes = {}
    for r in rows:
        codes.setdefault(pair(r), set()).add(r[0])
    return [r for r in rows
            if len(codes[pair(r)]) == 1
            and (r[7] < 2500 or r[1] in HIGH_PRICED)
            and 0 <= (dt.date.fromisoformat(r[10]) - dt.date.fromisoformat(r[9])).days <= 45]


def main():
    os.makedirs(OUT, exist_ok=True)
    today = dt.datetime.now(dt.timezone.utc).date()
    cut = (today - dt.timedelta(days=DAYS)).isoformat()
    old, seen = load("feed.json", {}), load("seen.json", {})
    seen = {a: d for a, d in seen.items() if d >= cut}
    tickers = {}
    for v in json.loads(get(f"{SEC}/files/company_tickers.json")).values():
        tickers.setdefault(str(v["cik_str"]), (v["ticker"], tidy(v["title"])))

    todo = {}
    for f in current("4"):
        if f[0] == "4" and f[1] not in seen and f[2] >= cut:
            todo[f[1]] = (f[2], f"edgar/data/{f[5][0][1]}/{f[1].replace('-', '')}/{f[1]}.txt")
    for n in range(DAYS + 1):  # daily lists fill in anything missed
        d = today - dt.timedelta(days=n)
        if d.weekday() > 4:
            continue
        try:
            idx = get(f"{SEC}/Archives/edgar/daily-index/{d.year}/QTR{(d.month + 2) // 3}/form.{d:%Y%m%d}.idx", 1)
        except Exception:
            continue  # holiday, or not published yet
        for line in idx.splitlines():
            if line.startswith("4 "):
                p = line.split()[-1]
                a = p.split("/")[-1][:-4]
                if a not in seen:
                    todo.setdefault(a, (d.isoformat(), p))
    print("new Form 4 filings:", len(todo))

    def one(item):
        a, (filed, path) = item
        try:
            return a, filed, parse_form4(get(f"{SEC}/Archives/{path}"), a, filed, tickers)
        except Exception as e:
            print("skipped", a, e)
            return a, filed, None

    trades = [r for r in old.get("trades", []) if r[10] >= cut]
    with ThreadPoolExecutor(6) as pool:
        for a, filed, rows in pool.map(one, todo.items()):
            if rows is not None:  # failures stay unseen and are retried next run
                seen[a] = filed
                trades += rows
    if todo and sum(a in seen for a in todo) < len(todo) / 2:
        sys.exit("Most filings failed to load; keeping the previous feed.")
    uniq = {}
    for r in sorted(trades, key=lambda r: r[11]):  # joint filings can report the same trade twice
        uniq.setdefault((r[0], r[3], r[6], r[7], r[9]), r)
    floor = {"P": 5000, "S": 100000}
    trades = sorted((r for r in clean(uniq.values()) if r[6] * r[7] >= floor[r[0]]), key=lambda r: (r[10], r[9]), reverse=True)

    ev = {e[5]: e for e in old.get("events", []) if e[6] >= cut}
    for form, kind in (("8-K", "E"), ("SCHEDULE+13D", "K"), ("SCHEDULE+13G", "K")):
        try:
            for f, acc, filed, upd, items, parties in current(form):
                subj = next((p for p in parties if p[2] in ("Filer", "Subject")), None)
                by = next((p[0] for p in parties if p[2] == "Filed by"), "")
                if subj and subj[1] in tickers and acc not in ev:
                    ev[acc] = [kind, tickers[subj[1]][0], tickers[subj[1]][1], subj[1],
                               ",".join(items) if kind == "E" else f + "|" + tidy(by), acc, filed, upd]
        except Exception as e:
            print("events", form, e)
    events = sorted(ev.values(), key=lambda e: e[7], reverse=True)
    events = [e for e in events if e[0] == "E"][:400] + [e for e in events if e[0] == "K"][:200]

    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for name, data in (("feed.json", {"updated": now, "days": DAYS, "trades": trades, "events": events}), ("seen.json", seen)):
        with open(os.path.join(OUT, name), "w") as f:
            json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    print("buys", sum(r[0] == "P" for r in trades), "sells", sum(r[0] == "S" for r in trades), "events", len(events))


if __name__ == "__main__":
    main()
