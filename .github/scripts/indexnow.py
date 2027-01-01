"""Notify IndexNow only about public sitemap pages changed in a GitHub Pages push."""
import json
import os
import subprocess
import time
from pathlib import Path
from urllib import request, error, parse
from xml.etree import ElementTree as ET

BASE = "https://willemcoops.github.io/familie-coops/"
KEY_FILE = "208b9bfc59d7bf785ef6930534fe8d3d.txt"
ENDPOINT = "https://api.indexnow.org/indexnow"
NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}

def git(*args):
    return subprocess.check_output(["git", *args])

def sitemap(raw):
    urls = []
    for el in ET.fromstring(raw).findall("s:url/s:loc", NS):
        url = (el.text or "").strip()
        if not url.startswith(BASE):
            raise ValueError("Sitemap URL outside this project: " + url)
        path = parse.unquote(url[len(BASE):])
        if "?" in url or "#" in url or ".." in path.split("/"):
            raise ValueError("Unsupported sitemap URL: " + url)
        urls.append(url)
    return set(urls)

def filename(url):
    return parse.unquote(url[len(BASE):]) or "index.html"

def get(url):
    req = request.Request(url, headers={"User-Agent": "FamilieCoops-IndexNow/1.0", "Cache-Control": "no-cache"})
    with request.urlopen(req, timeout=15) as res:
        return res.read()

def choose(current, previous, changed, initial):
    if initial:
        return current
    return {u for u in current if u not in previous or filename(u) in changed} | {
        u for u in previous if u not in current and filename(u) in changed and not Path(filename(u)).exists()
    }

def normalized(data):
    return data.replace(b"\r\n", b"\n").strip()

def published(url, current):
    path = Path(filename(url))
    if url in current:
        return path.is_file() and normalized(get(url)) == normalized(path.read_bytes())
    try:
        get(url)
    except error.HTTPError as exc:
        return exc.code in (404, 410)
    return False

def main():
    key = Path(KEY_FILE).read_text(encoding="utf-8").strip()
    if not key or KEY_FILE != key + ".txt":
        raise RuntimeError("IndexNow verification file mismatch")
    current = sitemap(Path("sitemap.xml").read_bytes())
    before = os.environ.get("BEFORE_SHA", "")
    initial = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    changed = set()
    previous = set()
    if not initial:
        if not before or set(before) == {"0"}:
            initial = True
        else:
            changed = set(git("diff", "--name-only", "-z", "--no-renames", before, "HEAD").decode("utf-8").split("\0")) - {""}
            previous = sitemap(git("show", before + ":sitemap.xml"))
            if KEY_FILE in changed:
                initial = True
    targets = sorted(choose(current, previous, changed, initial))
    if not targets:
        print("No public sitemap pages changed.")
        return
    # Wait until the public Pages deployment serves the actual version, not the previous one.
    waiting = set(targets)
    for attempt in range(12):
        try:
            if get(BASE + KEY_FILE).decode("utf-8").strip() == key and sitemap(get(BASE + "sitemap.xml")) == current:
                for url in list(waiting):
                    try:
                        if published(url, current):
                            waiting.remove(url)
                    except (OSError, ValueError):
                        pass
                if not waiting:
                    break
        except (OSError, ValueError):
            pass
        print(f"Waiting for GitHub Pages deployment ({attempt + 1}/12); {len(waiting)} pages unconfirmed.", flush=True)
        time.sleep(20)
    else:
        raise RuntimeError("Live deployment not confirmed; no IndexNow request sent. Re-run after publication.")
    payload = {"host": parse.urlsplit(BASE).hostname, "key": key, "keyLocation": BASE + KEY_FILE, "urlList": targets}
    req = request.Request(ENDPOINT, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
    with request.urlopen(req, timeout=30) as res:
        if res.status not in (200, 202):
            raise RuntimeError(f"Unexpected IndexNow response: {res.status}")
        print(f"IndexNow received {len(targets)} URLs; HTTP {res.status}. This is not an indexing guarantee.")

if __name__ == "__main__":
    main()
