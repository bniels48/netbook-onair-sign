"""Theme packs for the door sign.

A theme is a folder with a theme.json, a theme.css and optional pictures/fonts. Theme packs are
GitHub repositories with an index.json at the top (see tools/build_index.py in the themes repo).
Themes can only restyle the sign: there is no script in the format, every file is checked against
the SHA-256 in the index, and CSS that points at another server is refused (the sign page's
Content-Security-Policy blocks it as a second line of defence).
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request

FORMAT = 1
DEFAULT_REPO = "bniels48/doorsign-themes"
RAW = "https://raw.githubusercontent.com/%s/%s/%s"
UA = {"User-Agent": "netbook-onair-sign"}
MAX_REPOS, MAX_THEMES, MAX_FILES = 12, 200, 16
MAX_INDEX, MAX_FILE, MAX_TOTAL, MAX_CSS = 512 * 1024, 1024 * 1024, 3 * 1024 * 1024, 128 * 1024
ICON_STYLES = ("flat", "glossy", "line")
TYPES = {"css": "text/css; charset=utf-8", "json": "application/json", "png": "image/png", "jpg": "image/jpeg",
         "webp": "image/webp", "svg": "image/svg+xml", "woff2": "font/woff2", "txt": "text/plain; charset=utf-8"}
ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}\.(%s)" % "|".join(TYPES))
SLUG_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
REF_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")


class ThemeError(Exception):
    """Something the person can act on; the message is shown on the themes page."""


def parse_repo(text):
    """'owner/repo', 'owner/repo@branch' or a github.com link -> (slug, ref)."""
    s = re.sub(r"[?#].*$", "", str(text or "").strip())
    s = re.sub(r"^(https?://)?(www\.)?github\.com/", "", s, flags=re.I).strip("/")
    ref = "HEAD"
    m = re.fullmatch(r"([^/]+/[^/]+)/tree/([^/]+)", s)
    if m:
        s, ref = m.group(1), m.group(2)
    elif "@" in s:
        s, ref = s.split("@", 1)
    s = re.sub(r"\.git$", "", s)
    if not SLUG_RE.fullmatch(s) or not REF_RE.fullmatch(ref) or ".." in s + ref:
        raise ThemeError("That doesn't look like a GitHub repository. Use owner/name or a github.com link.")
    return s, ref


def _css_unescape(s):
    def one(m):
        try:
            return chr(int(m.group(1), 16))
        except (ValueError, OverflowError):
            return "?"
    s = re.sub(r"\\([0-9a-fA-F]{1,6})[ \t\r\n\f]?", one, s)
    return re.sub(r"\\(.)", r"\1", s, flags=re.S)


def check_css(text, files):
    """Refuse CSS that could load anything from outside the pack."""
    if len(text.encode("utf-8")) > MAX_CSS:
        raise ThemeError("theme.css is too big")
    flat = _css_unescape(re.sub(r"/\*.*?\*/", " ", text, flags=re.S))

    def url(m):
        u = m.group(1).strip().strip("\"'").strip()
        if re.match(r"data:(image/(svg\+xml|png|jpeg|webp)|font/woff2)[;,]", u, re.I) or re.fullmatch(r"#[\w-]+", u):
            return " "
        if u in files:
            return " "
        raise ThemeError("theme.css points at %r, which isn't in the pack" % u[:60])
    rest = re.sub(r"url\(\s*(\"[^\"]*\"|'[^']*'|[^)]*)\s*\)", url, flat, flags=re.I)
    if re.search(r"@import|</|expression\s*\(|-moz-binding|image-set\s*\(|\bsrc\s*\(", rest, re.I):
        raise ThemeError("theme.css uses something that isn't allowed in themes")
    if re.search(r"url\s*\(|https?:|//", rest, re.I):
        raise ThemeError("theme.css points at another website")


def clean_meta(d):
    """The parts of a theme description we trust, cut down to plain short strings."""
    if not isinstance(d, dict) or not ID_RE.fullmatch(str(d.get("id", ""))):
        raise ThemeError("a theme has a missing or bad id")
    t = lambda k, n: str(d.get(k) or "").strip()[:n]
    o = d.get("options") if isinstance(d.get("options"), dict) else {}
    return {"id": d["id"], "name": t("name", 40) or d["id"], "author": t("author", 40), "version": t("version", 16) or "1.0",
            "description": t("description", 240),
            "options": {"wallpaper": bool(o.get("wallpaper", True)),
                        "icons": o.get("icons") if o.get("icons") in ICON_STYLES else "flat"}}


def clean_index(d):
    if not isinstance(d, dict) or d.get("format") != FORMAT or not isinstance(d.get("themes"), list):
        raise ThemeError("This repository's index.json isn't a door sign theme pack (or needs a newer sign).")
    out, seen = [], set()
    for x in d["themes"][:MAX_THEMES]:
        try:
            m = clean_meta(x)
            files = []
            for f in x.get("files", []):
                if not FILE_RE.fullmatch(str(f["name"])) or not re.fullmatch(r"[0-9a-f]{64}", str(f["sha256"])):
                    raise ThemeError("bad file entry")
                files.append({"name": f["name"], "sha256": f["sha256"]})
            names = [f["name"] for f in files]
            if m["id"] in seen or not {"theme.json", "theme.css"} <= set(names) or len(files) > MAX_FILES:
                raise ThemeError("bad theme entry")
        except (ThemeError, KeyError, TypeError, AttributeError):
            continue                       # one broken theme doesn't hide the others
        seen.add(m["id"])
        m["files"] = files
        m["preview"] = "preview.png" if "preview.png" in names else ""
        out.append(m)
    return {"name": str(d.get("name") or "").strip()[:60], "themes": out}


def download(url, limit):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ThemeError("Not found on GitHub (is the repository public, with an index.json?)")
        raise ThemeError("GitHub answered with error %d" % e.code)
    except OSError:
        raise ThemeError("Can't reach GitHub from the sign")
    if len(data) > limit:
        raise ThemeError("A file in this pack is too big")
    return data


def pin(slug, ref):
    """The commit a branch points at right now. raw.githubusercontent.com caches branches for five minutes, file by
    file, so a fresh index can arrive with an old stylesheet; a commit's files never change."""
    try:
        url = "https://github.com/%s/raw/%s/index.json" % (slug, ref)
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            m = re.fullmatch(r"https://raw\.githubusercontent\.com/[^/]+/[^/]+/([0-9a-f]{40})/index\.json", r.geturl())
            return m.group(1) if m else ref
    except OSError:
        return ref          # the download that follows explains what's wrong


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Store:
    """Installed themes, the list of repositories and which theme is active."""

    def __init__(self, root, fetch=download, pin=pin):
        self.dir = os.path.join(root, "themes")
        self.state_file = os.path.join(root, "themes.json")
        self.fetch, self.pin = fetch, pin
        self.lock = threading.RLock()       # held while files change, never while downloading
        self.work = threading.Lock()        # one download job at a time
        self.indexes = {}                   # slug -> {"name","themes","error","t"}
        os.makedirs(self.dir, exist_ok=True)
        for n in os.listdir(self.dir):      # leftovers from an interrupted install
            if n.startswith("."):
                shutil.rmtree(os.path.join(self.dir, n), ignore_errors=True)
        s = {}
        try:
            with open(self.state_file) as f:
                s = json.load(f)
        except Exception:
            pass
        self.repos = []
        for r in s.get("repos", [DEFAULT_REPO]) if isinstance(s, dict) else [DEFAULT_REPO]:
            try:
                self.repos.append(parse_repo(r))
            except ThemeError:
                pass
        self.active = str(s.get("active") or "") if isinstance(s, dict) else ""
        self.rev = int(time.time() * 1000)
        self._load_active()

    # -- helpers --
    def _save(self):
        repos = [s if r == "HEAD" else s + "@" + r for s, r in self.repos]
        _write(self.state_file, json.dumps({"active": self.active, "repos": repos}).encode())

    def _path(self, key):
        slug, _, tid = str(key).rpartition("/")
        if not SLUG_RE.fullmatch(slug) or not ID_RE.fullmatch(tid):
            raise ThemeError("Unknown theme")
        return os.path.join(self.dir, slug.lower().replace("/", "~") + "~" + tid)

    def _meta(self, path):
        with open(os.path.join(path, "theme.json"), encoding="utf-8") as f:
            return json.load(f)

    def _load_active(self):
        """Keep what every /state answer needs in memory; a missing or broken theme means the built-in look."""
        self.options, self.active_dir = {"wallpaper": True, "icons": "flat"}, None
        if self.active:
            try:
                p = self._path(self.active)
                self.options, self.active_dir = clean_meta(self._meta(p))["options"], p
            except Exception:
                self.active = ""

    def state(self):
        return {"rev": self.rev, "key": self.active, **self.options}

    def read_active(self, name):
        """-> (bytes, content type) of a file in the active theme, or None."""
        with self.lock:
            return self._read(self.active_dir, name)

    def read_installed(self, key, name):
        with self.lock:
            return self._read(self._path(key), name)

    def _read(self, folder, name):
        if folder and FILE_RE.fullmatch(name):
            try:
                with open(os.path.join(folder, name), "rb") as f:
                    return f.read(), TYPES[name.rsplit(".", 1)[1]]
            except OSError:
                pass
        return (b"", TYPES["css"]) if name == "theme.css" else None

    # -- what the themes page shows --
    def installed(self):
        out = {}
        for n in sorted(os.listdir(self.dir)):
            if n.startswith("."):
                continue
            try:
                p = os.path.join(self.dir, n)
                raw = self._meta(p)
                m = clean_meta(raw)
                m["key"] = "%s/%s" % (raw["repo"], m["id"])
                m["preview"] = os.path.exists(os.path.join(p, "preview.png"))
                m["sum"] = str(raw.get("sum", ""))
                out[m["key"].lower()] = m
            except Exception:
                continue
        return out

    def view(self):
        with self.lock:
            inst, repos = self.installed(), []
            for slug, ref in self.repos:
                ix = self.indexes.get(slug.lower(), {})
                items = []
                for m in ix.get("themes", []):
                    key = "%s/%s" % (slug, m["id"])
                    have = inst.get(key.lower())
                    items.append({k: m[k] for k in ("id", "name", "author", "version", "description")} | {
                        "key": key, "installed": bool(have), "update": bool(have) and have["sum"] != _sum(m["files"]),
                        "previewUrl": RAW % (slug, ix.get("at") or ref, "themes/%s/preview.png" % m["id"]) if m["preview"] else ""})
                repos.append({"slug": slug, "ref": ref, "name": ix.get("name") or slug, "error": ix.get("error", ""),
                              "loaded": bool(ix), "themes": items})
            for m in inst.values():
                m.pop("sum", None)
            return {"active": self.active, "installed": list(inst.values()), "repos": repos}

    # -- repositories --
    def _load_index(self, slug, ref):
        at = self.pin(slug, ref)
        data = self.fetch(RAW % (slug, at, "index.json"), MAX_INDEX)
        try:
            d = json.loads(data.decode("utf-8"))
        except ValueError:
            raise ThemeError("This repository's index.json can't be read")
        return dict(clean_index(d), at=at)

    def refresh(self):
        with self.work:
            for slug, ref in list(self.repos):
                try:
                    ix = self._load_index(slug, ref)
                except ThemeError as e:
                    ix = dict(self.indexes.get(slug.lower()) or {"name": "", "themes": []}, error=str(e))
                with self.lock:
                    self.indexes[slug.lower()] = ix
        return self.view()

    def add_repo(self, text):
        slug, ref = parse_repo(text)
        if any(s.lower() == slug.lower() for s, _ in self.repos):
            raise ThemeError("That repository is already on the list")
        if len(self.repos) >= MAX_REPOS:
            raise ThemeError("That's the most repositories the sign can hold; remove one first")
        with self.work:
            ix = self._load_index(slug, ref)            # only add it if it really is a theme pack
            with self.lock:
                self.indexes[slug.lower()] = ix
                self.repos.append((slug, ref))
                self._save()
        return self.view()

    def remove_repo(self, slug):
        """Forget a repository. Themes already installed from it stay."""
        with self.lock:
            self.repos = [r for r in self.repos if r[0].lower() != str(slug).lower()]
            self.indexes.pop(str(slug).lower(), None)
            self._save()
        return self.view()

    # -- themes --
    def install(self, key):
        path = self._path(key)
        slug, _, tid = str(key).rpartition("/")
        with self.work:
            ref = next((r for s, r in self.repos if s.lower() == slug.lower()), None)
            if ref is None:
                raise ThemeError("Add the repository first")
            ix = self._load_index(slug, ref)            # always install against a fresh index
            m = next((x for x in ix["themes"] if x["id"] == tid), None)
            if not m:
                raise ThemeError("That theme isn't in the repository any more")
            files, total = {}, 0
            for f in m["files"]:
                data = self.fetch(RAW % (slug, ix["at"], "themes/%s/%s" % (tid, f["name"])), MAX_FILE)
                total += len(data)
                if hashlib.sha256(data).hexdigest() != f["sha256"]:
                    raise ThemeError("%s doesn't match the pack's index.json, so it wasn't installed. The pack's author needs to rebuild the index." % f["name"])
                if total > MAX_TOTAL:
                    raise ThemeError("This theme is too big for the sign")
                files[f["name"]] = data
            try:
                check_css(files["theme.css"].decode("utf-8"), set(files))
            except UnicodeDecodeError:
                raise ThemeError("theme.css isn't plain text")
            meta = {k: v for k, v in m.items() if k not in ("files", "preview")}
            meta["repo"], meta["sum"] = slug, _sum(m["files"])
            files["theme.json"] = json.dumps(meta, indent=1).encode()
            tmp = os.path.join(self.dir, ".new-" + tid)
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp)
            for n, data in files.items():
                _write(os.path.join(tmp, n), data)
            with self.lock:
                self.indexes[slug.lower()] = ix
                shutil.rmtree(path, ignore_errors=True)
                os.replace(tmp, path)
                if self.active.lower() == str(key).lower():
                    self._load_active()
                    self.rev = int(time.time() * 1000)
        return self.view()

    def remove(self, key):
        with self.lock:
            if self.active.lower() == str(key).lower():
                self.apply("")
            shutil.rmtree(self._path(key), ignore_errors=True)
        return self.view()

    def apply(self, key):
        """Switch the sign to an installed theme; "" is the built-in look."""
        with self.lock:
            if key and not os.path.isfile(os.path.join(self._path(key), "theme.css")):
                raise ThemeError("Install that theme first")
            self.active = str(key or "")
            self._load_active()
            self.rev = int(time.time() * 1000)
            self._save()
        return self.view()


def _sum(files):
    return hashlib.sha256("".join(sorted(f["name"] + f["sha256"] for f in files)).encode()).hexdigest()[:16]
