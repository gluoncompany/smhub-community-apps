#!/usr/bin/env python3
"""The tool of the community app list.

    tools/apps.py package PATH [--out DIR]     look at an app in a folder on your computer and make its package
    tools/apps.py check [--base REF]           look at the apps of the list (REF: only those that differ from it)
    tools/apps.py site --out DIR [--live URL]  look up the latest release of every app and write what the hubs read;
                                               URL: what they read now. Nothing is written when nothing changed.

Python's standard library and git, nothing else. Nothing that belongs to an app is ever run here.
"""

import argparse
import concurrent.futures
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_FILE = 10 * 1024 * 1024
MAX_APP = 20 * 1024 * 1024
MAX_FILES = 2000
MAX_ICON = 32 * 1024
# older releases of an app that are kept for hubs that the newest one does not fit
MAX_OLDER = 4
# the form of the list, also its folder on the site. Hubs ignore fields they do not know, so a new field needs no new
# number. A change that hubs in use would misunderstand does: it is published beside this one, not instead of it.
LIST_FORMAT = 1
# the form of control/schema.json
SCHEMA = 1

NAME = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")
REPOSITORY = re.compile(r"https://github\.com/[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
VERSION = re.compile(r"[0-9]+(\.[0-9]+){1,3}([a-z][a-z0-9.]*)?-[0-9]+")
OS_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
PATH_PART = re.compile(r"[A-Za-z0-9_@+.][A-Za-z0-9_@+. -]*")
LICENSE_FILE = re.compile(r"(LICEN[CS]E|COPYING)", re.I)
LICENSES = {
    "0BSD", "AGPL-3.0", "AGPL-3.0-only", "AGPL-3.0-or-later", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause",
    "BSL-1.0", "EUPL-1.2", "GPL-2.0", "GPL-2.0-only", "GPL-2.0-or-later", "GPL-3.0", "GPL-3.0-only",
    "GPL-3.0-or-later", "ISC", "LGPL-2.1", "LGPL-2.1-or-later", "LGPL-3.0", "LGPL-3.0-or-later", "MIT",
    "MPL-2.0", "Unlicense", "Zlib",
}
ENTRY_FIELDS = {"name", "repository", "category"}
# the hub has their names in every language; a new one needs a new version of the hub's page
CATEGORIES = (
    "radio", "automation", "energy", "network", "media", "climate", "lighting", "security", "monitoring", "notifications", "dashboards",
    "bridges", "backup", "hardware", "tools",
)
# what an app may need of the hub; the names of the features are the hub's own (/api/v2/system)
MODELS = ("essential", "premium", "nano", "nanomr")
FEATURES = (
    "ambient_light", "audio", "bluetooth", "buzzer", "ir", "lte", "poe", "sd_slot", "silabs_radio", "ti_radio", "wifi", "zwave",
)
SCRIPTS = ("preinst", "postinst", "prerm", "postrm")
CONTROL_FILES = {"control", "openrc", "schema.json", "CHANGELOG.md", "conffiles", *SCRIPTS}
NEEDED_FIELDS = ("Package", "Version", "Architecture", "Maintainer", "Homepage", "Description", "Required-OS-Version")
ALLOWED_FIELDS = {*NEEDED_FIELDS, "Depends", "Priority", "Section", "License"}
# places worth a look for anybody who reads the code
LOOK_AT = (
    ("downloads something", re.compile(rb"\b(curl|wget|urlopen|pip3? install|npm (i|install|ci)|git clone)\b")),
    ("runs text as a program", re.compile(rb"\b(eval|exec)\s*\(|base64 (-d|--decode)|\| *(sh|bash)\b|shell=True")),
    ("changes the hub's packages or OS", re.compile(rb"\b(opkg|rauc|fw_setenv|flashcp|mkfs|dd if=)")),
    ("touches accounts or keys", re.compile(rb"/etc/(passwd|shadow|sudoers)|authorized_keys|\.ssh/|/etc/opkg|backend\.db")),
    ("touches other folders", re.compile(rb"rm -rf? |/etc/|/mnt/|/var/lib/|/boot\b")),
)


class Stop(Exception):
    """The app cannot be looked at at all."""


class Gone(Exception):
    """The app cannot be had any more: no repository, or no release with a package."""


class App:
    """One app: its entry in the list, its files, and what was found."""

    def __init__(self, entry):
        self.entry = entry
        self.name = entry.get("name", "?")
        self.files = {}  # app/... and control/...: bytes
        self.mtime = 0
        self.release = {}  # what GitHub says about it
        self.control = {}
        self.port = None
        self.icon = None
        self.requires = {}
        self.descriptions = {}  # language: the description in it
        self.errors = []
        self.look = []

    def error(self, text):
        self.errors.append(text)


def load_reserved():
    with open(os.path.join(ROOT, "reserved.json"), encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- the list

def git(*args, cwd=ROOT):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https", GIT_CONFIG_NOSYSTEM="1")
    r = subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, env=env, timeout=300)
    if r.returncode != 0:
        raise Stop(f"git {args[0]}: {r.stderr.decode(errors='replace').strip()[-300:]}")
    return r.stdout


def read_entry(file_name, text):
    """An entry of the list, and what is wrong with it."""
    try:
        entry = json.loads(text)
    except ValueError as e:
        return None, [f"apps/{file_name} is not valid JSON: {e}"]
    if not isinstance(entry, dict):
        return None, [f"apps/{file_name} must be one object"]
    errors = [f'"{key}" is missing' for key in sorted(ENTRY_FIELDS - set(entry))]
    errors += [f'"{key}" is not a known field' for key in sorted(set(entry) - ENTRY_FIELDS)]
    rules = (
        ("name", NAME, "lower case letters, digits and single dashes, starting with a letter"),
        ("repository", REPOSITORY, "https://github.com/<account>/<repository>"),
    )
    for key, rule, text_ in rules:
        value = entry.get(key)
        if key in entry and not (isinstance(value, str) and rule.fullmatch(value)):
            errors.append(f'"{key}" must be {text_}')
    if "category" in entry and entry["category"] not in CATEGORIES:
        errors.append(f'"category" must be one of {", ".join(CATEGORIES)}')
    name = entry.get("name")
    if isinstance(name, str):
        if len(name) > 40:
            errors.append('"name" is longer than 40 characters')
        if file_name != f"{name}.json":
            errors.append(f"the file must be called apps/{name}.json")
    return entry, errors


def read_withdrawn():
    """Apps that must not come back, and what hubs that have them tell: {name: {"reason": ..., "harmful": ...}}."""
    with open(os.path.join(ROOT, "withdrawn.json"), encoding="utf-8") as f:
        withdrawn = json.load(f)
    for name, w in withdrawn.items():
        fits = NAME.fullmatch(name) and isinstance(w, dict) and set(w) == {"reason", "harmful"} and isinstance(w["harmful"], bool)
        if not fits or not isinstance(w["reason"], str) or not re.fullmatch(r"[^\x00-\x1f]{1,300}", w["reason"]):
            raise Stop(f'withdrawn.json: {name} needs "reason", one line of at most 300 characters, and "harmful", true or false')
    return withdrawn


def read_list(ref=None):
    """Every entry of the list: from the working folder, or as it was at a git reference."""
    texts = {}
    if ref is None:
        folder = os.path.join(ROOT, "apps")
        for n in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            with open(os.path.join(folder, n), encoding="utf-8") as f:
                texts[n] = f.read()
    else:
        for p in git("ls-tree", "--name-only", ref, "apps/").decode().split():
            texts[p[len("apps/"):]] = git("show", f"{ref}:{p}").decode("utf-8")
    return {n: read_entry(n, t) for n, t in texts.items()}


# ---------------------------------------------------------------- GitHub: the newest release

# apps in one question to GitHub; a thousand apps are twenty questions
TOGETHER = 50
QUESTION = """fragment App on Repository {
  isPrivate isArchived stargazerCount forkCount licenseInfo { spdxId }
  latestRelease { tagName publishedAt releaseAssets(first: 20) { nodes { name updatedAt } } }
  releases(first: 30, orderBy: {field: CREATED_AT, direction: DESC}) {
    nodes { tagName releaseAssets(first: 10) { nodes { name downloadCount } } }
  }
}"""


def fetch(url, data=None, token=None):
    headers = {"User-Agent": "smhub-community-apps"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=90)


def github(question):
    """An answer of GitHub's GraphQL API."""
    token = os.environ.get("GH_TOKEN")
    if not token:
        raise Stop("GitHub answers this only with a token in GH_TOKEN, for example: GH_TOKEN=$(gh auth token)")
    try:
        with fetch("https://api.github.com/graphql", json.dumps({"query": question}).encode(), token) as r:
            return json.load(r)
    except (OSError, ValueError) as e:
        raise Stop(f"GitHub does not answer: {e}")


def download(url, missing=False):
    """A file; with `missing`, None when it is not there."""
    try:
        with fetch(url) as r:
            data = r.read(MAX_APP + 1)
    except OSError as e:
        if missing and isinstance(e, urllib.error.HTTPError) and e.code == 404:
            return None
        raise Stop(f"{url} cannot be downloaded: {e}")
    if len(data) > MAX_APP:
        raise Stop(TOO_LARGE)
    return data


def newest(entries, api=github):
    """What GitHub says about the apps and their latest releases: {name: what it says, or why the app has none}."""
    out = {}
    for start in range(0, len(entries), TOGETHER):
        group = entries[start : start + TOGETHER]
        question = "query {\n"
        for i, e in enumerate(group):
            owner, name = e["repository"].split("/")[3:]
            question += f"  a{i}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{ ...App }}\n"
        try:
            answer = api(question + "}\n" + QUESTION)
            data = answer.get("data")
            if not isinstance(data, dict):
                raise Stop(f"GitHub does not answer: {(answer.get('errors') or [{}])[0].get('message')}")
        except Stop as e:
            out.update({e_["name"]: e for e_ in group})
            continue
        missing = {(e.get("path") or [None])[0] for e in answer.get("errors") or [] if e.get("type") == "NOT_FOUND"}
        for i, e in enumerate(group):
            if data.get(f"a{i}") is None and f"a{i}" not in missing:
                out[e["name"]] = Stop("GitHub does not answer about this repository")
                continue
            try:
                out[e["name"]] = release_of(e["repository"], data.get(f"a{i}"))
            except (Stop, Gone) as why:
                out[e["name"]] = why
    return out


def packages_of(release):
    """The .ipk files of a release. GitHub may put empty entries into its lists."""
    return [a for a in ((release or {}).get("releaseAssets") or {}).get("nodes") or [] if a and a["name"].endswith(".ipk")]


def address(repository, release, file):
    return f"{repository}/releases/download/{urllib.parse.quote(release['tagName'], safe='')}/{urllib.parse.quote(file['name'])}"


def release_of(repository, info):
    if not info or info["isPrivate"]:
        raise Gone("the repository is not there, or is not public")
    if info["isArchived"]:
        raise Gone("the repository is archived")
    license_ = (info["licenseInfo"] or {}).get("spdxId")
    if license_ not in LICENSES:
        raise Stop(f"the repository needs an open source license that GitHub recognizes, not {license_}")
    release = info["latestRelease"]
    files = packages_of(release)
    if not files:
        raise Gone("the latest release has no .ipk file")
    if len(files) > 1:
        raise Stop("the latest release has more than one .ipk file")
    return {
        "author": repository.split("/")[3], "license": license_, "stars": info["stargazerCount"], "forks": info["forkCount"],
        "downloads": sum(a["downloadCount"] for r in info["releases"]["nodes"] or [] for a in packages_of(r)),
        "url": address(repository, release, files[0]),
        "there": [address(repository, r, a) for r in info["releases"]["nodes"] or [] for a in packages_of(r)],
        "file": files[0]["name"], "updated": release["publishedAt"], "changed": files[0]["updatedAt"],
    }


# ---------------------------------------------------------------- an app's files

def wanted(path):
    if path.split("/")[0] in ("app", "control", "translations"):
        return True
    return "/" not in path and (path == "CHANGELOG.md" or bool(LICENSE_FILE.match(path)))


def too_large(size, total, count):
    return size > MAX_FILE or total > MAX_APP or count >= MAX_FILES


TOO_LARGE = f"too large: at most {MAX_FILE >> 20} MB a file, {MAX_APP >> 20} MB and {MAX_FILES} files an app"


def unpack(data, name):
    """The files of a package, as they lie in an app's folder: control/... and app/..."""
    if not data.startswith(b"!<arch>\n"):
        raise Stop("the .ipk file is not a package as opkg-build or tools/apps.py makes it")
    parts, at = {}, 8
    while at + 60 <= len(data):
        head = data[at : at + 60]
        try:
            size = int(head[48:58])
        except ValueError:
            raise Stop("the .ipk file is damaged")
        parts[head[:16].decode("ascii", "replace").strip().rstrip("/")] = data[at + 60 : at + 60 + size]
        at += 60 + size + size % 2
    files, total = {}, 0
    for part, home, folder in (("control.tar.gz", "", "control/"), ("data.tar.gz", f"opt/{name}/", "app/")):
        if part not in parts:
            raise Stop(f"the .ipk file has no {part}")
        try:
            with tarfile.open(fileobj=io.BytesIO(parts[part]), mode="r:gz") as tar:
                for m in tar:
                    path = re.sub(r"^(\./)+", "", m.name)
                    if m.isdir():
                        if path not in ("", ".") and not f"{path}/".startswith(home) and not home.startswith(f"{path}/"):
                            raise Stop(f"the package has the folder /{path}: everything must be in /opt/{name}")
                        continue
                    if not m.isfile():
                        raise Stop(f"{path}: links and devices are not allowed")
                    if not path.startswith(home):
                        raise Stop(f"the package has the file /{path}: everything must be in /opt/{name}")
                    total += m.size
                    if too_large(m.size, total, len(files)):
                        raise Stop(TOO_LARGE)
                    files[folder + path[len(home) :]] = tar.extractfile(m).read()
        except (tarfile.TarError, OSError, EOFError) as e:
            raise Stop(f"{part} cannot be read: {e}")
    return files


def read_folder(folder):
    files, newest, total = {}, 0, 0
    for base, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__"))
        for n in sorted(names):
            full = os.path.join(base, n)
            path = os.path.relpath(full, folder).replace(os.sep, "/")
            if not wanted(path):
                continue
            if os.path.islink(full):
                raise Stop(f"{path}: links are not allowed")
            total += os.path.getsize(full)
            if too_large(os.path.getsize(full), total, len(files)):
                raise Stop(TOO_LARGE)
            with open(full, "rb") as f:
                files[path] = f.read()
            newest = max(newest, int(os.path.getmtime(full)))
    return files, newest


# ---------------------------------------------------------------- versions, ordered as the hub orders them

def _order(c):
    if c == "~":
        return -1
    if c == "" or c.isdigit():
        return 0
    return ord(c) if c.isalpha() else ord(c) + 256


def _compare_part(a, b):
    i = j = 0
    while i < len(a) or j < len(b):
        while (i < len(a) and not a[i].isdigit()) or (j < len(b) and not b[j].isdigit()):
            x, y = _order(a[i : i + 1]), _order(b[j : j + 1])
            if x != y:
                return 1 if x > y else -1
            i, j = i + 1, j + 1
        m, n = i, j
        while a[m : m + 1].isdigit():
            m += 1
        while b[n : n + 1].isdigit():
            n += 1
        x, y = int(a[i:m] or 0), int(b[j:n] or 0)
        if x != y:
            return 1 if x > y else -1
        i, j = m, n
    return 0


def compare_versions(a, b):
    (ua, _, ra), (ub, _, rb) = (v.rpartition("-") for v in (a, b))
    return _compare_part(ua, ub) or _compare_part(ra, rb)


# ---------------------------------------------------------------- the checks

def parse_control(data):
    fields, errors = {}, []
    for line in data.decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        m = re.fullmatch(r"([A-Za-z][A-Za-z0-9-]*):\s*(.*?)\s*", line)
        if not m:
            errors.append(f'control/control: each line must be "Field: value", not {line[:60]!r}')
        elif m.group(1) in fields:
            errors.append(f"control/control: {m.group(1)} is there twice")
        else:
            fields[m.group(1)] = m.group(2)
    return fields, errors


def check_control(app, listed, reserved):
    data = app.files.get("control/control")
    if data is None:
        return app.error("control/control is missing")
    app.control, errors = parse_control(data)
    app.errors += errors
    c = app.control
    for f in NEEDED_FIELDS:
        if not c.get(f):
            app.error(f"control/control: {f} is missing")
    for f in sorted(set(c) - ALLOWED_FIELDS):
        app.error(f"control/control: {f} is not allowed")
    if c.get("Package") and c["Package"] != app.name:
        app.error(f'control/control: Package is "{c["Package"]}", the list says "{app.name}"')
    if c.get("Version") and not VERSION.fullmatch(c["Version"]):
        app.error(f'control/control: Version "{c["Version"]}" must look like 1.2.3-1')
    if c.get("Architecture") and c["Architecture"] not in ("all", "riscv64"):
        app.error("control/control: Architecture must be all or riscv64")
    if c.get("Required-OS-Version") and not OS_VERSION.fullmatch(c["Required-OS-Version"]):
        app.error("control/control: Required-OS-Version must look like 1.0.0")
    if c.get("Homepage") and c["Homepage"] != app.entry["repository"]:
        app.error(f"control/control: Homepage must be the address of the app's repository: {app.entry['repository']}")
    if c.get("Section") != "community":
        app.error("control/control: Section must be community; tools/apps.py package writes it")
    if len(c.get("Description", "")) > 200:
        app.error("control/control: Description is longer than 200 characters")
    known = {*reserved["packages"], *reserved["base"], *listed}
    for d in filter(None, (x.strip() for x in c.get("Depends", "").split(","))):
        m = re.fullmatch(r"([a-z0-9][a-z0-9+.-]*)(\s*\((>=|<=|=|>>|<<)\s*[A-Za-z0-9.+~-]+\))?", d)
        if not m or m.group(1) not in known:
            app.error(f'control/control: Depends: "{d}" is in no channel of the hub')


def inside(path, folder):
    if not isinstance(path, str) or not path.startswith(folder + "/") or "//" in path:
        return False
    return not any(p in ("", ".", "..") for p in path.rstrip("/").split("/")[1:]) and path.rstrip("/") != folder


def check_schema(app, reserved):
    data = app.files.get("control/schema.json")
    if data is None:
        return app.error("control/schema.json is missing: without it the hub cannot show or start the app")
    try:
        schema = json.loads(data)
        system = schema["system"]
        if schema.get("schema", SCHEMA) != SCHEMA:
            raise ValueError(f'"schema" is the number of this format, {SCHEMA}')
        if not isinstance(system, dict) or not isinstance(schema.get("config", {}), dict):
            raise ValueError("not an object")
    except (ValueError, KeyError, TypeError) as e:
        return app.error(f'control/schema.json must be a JSON object with "system": {e}')
    home = f"/opt/{app.name}"

    def default(key):
        v = system.get(key)
        return v.get("default") if isinstance(v, dict) else None

    port = default("iframe_port")
    if port:
        low, high = reserved["port_range"]
        if not isinstance(port, int) or isinstance(port, bool) or not low <= port <= high:
            app.error(f"control/schema.json: iframe_port must be a number from {low} to {high}")
        elif port in reserved["ports"]:
            app.error(f"control/schema.json: port {port} is used by the hub or one of SMLIGHT's apps")
        else:
            app.port = port
    if default("service") is True:
        if "control/openrc" not in app.files:
            app.error("control/openrc is missing: the app says that it runs as a service")
        if system["service"].get("name", app.name) != app.name:
            app.error(f'control/schema.json: the service must be called "{app.name}"')
    dirs = default("data_dir") or []
    for d in dirs if isinstance(dirs, list) else [dirs]:
        if not inside(d, home):
            app.error(f"control/schema.json: data_dir must be inside {home}, not {d!r}: a reset of the app deletes it")
    sources = system.get("config_sources") or []
    for s in sources if isinstance(sources, list) else [sources]:
        if not isinstance(s, dict) or not inside(s.get("path"), home):
            app.error(f"control/schema.json: every path in config_sources must be inside {home}: the hub writes these files")
    check_requires(app, schema.get("requires", {}))
    check_translations(app, schema)
    icons = system.get("icons", {})
    if not isinstance(icons, dict):
        app.error('control/schema.json: icons must be like {"icon": "icon.svg"}')
        icons = {}
    for i in icons.values():
        data = app.files.get(f"app/{i}")
        if data is None:
            app.error(f"control/schema.json: the icon {i!r} is not in app/")
        elif not icon_kind(data):
            app.error(f"app/{i}: an icon must be an SVG or PNG file")
        elif len(data) > MAX_ICON:
            app.error(f"app/{i}: an icon may have {MAX_ICON >> 10} kB at most, not {len(data) // 1024 + 1}")
        elif icon_kind(data) == "svg" and re.search(rb"<script|\bon[a-z]+\s*=|javascript:|<foreignObject|<!ENTITY|href\s*=\s*[\"'](?!#|data:image/)", data, re.I):
            app.error(f"app/{i}: only a plain drawing, without scripts and without links")
        elif i == icons.get("icon"):
            app.icon = data
    for key, v in schema.get("config", {}).items():
        if not isinstance(v, dict) or not v.get("type"):
            app.error(f"control/schema.json: config.{key} must be an object with a type")
        elif v["type"] != "separator" and not (v.get("path") and sources):
            app.error(f"control/schema.json: config.{key}: settings need a path, and config_sources the file they are in")


def check_requires(app, requires):
    where = "control/schema.json: requires"
    if not isinstance(requires, dict):
        return app.error(f"{where} must be an object")
    for key in sorted(set(requires) - {"hub", "os", "board", "models", "not_models", "features"}):
        app.error(f"{where}.{key} is not known; it can have hub, os, board, models, not_models and features")
    for key, rule, like in (("hub", r"[0-9]+(\.[0-9]+){0,2}", "2.3.0"), ("os", r"[0-9]+(\.[0-9]+){0,2}", "1.0.3"), ("board", r"[0-9]\.[0-9]{2}", "1.00")):
        value = requires.get(key, {"oldest": like})
        if not isinstance(value, dict) or not value or set(value) - {"oldest", "newest"} or not all(isinstance(v, str) and re.fullmatch(rule, v) for v in value.values()):
            app.error(f'{where}.{key} must be like {{ "oldest": "{like}", "newest": "{like}" }}, or one of the two')
    if "oldest" in (requires.get("os") if isinstance(requires.get("os"), dict) else {}):
        app.error(f"{where}.os: the oldest OS belongs into Required-OS-Version in control/control")
    for key, known in (("models", MODELS), ("not_models", MODELS), ("features", FEATURES)):
        value = requires.get(key, [])
        if not isinstance(value, list) or not all(v in known for v in value) or (key in requires and not value):
            app.error(f"{where}.{key} must be a list of: {', '.join(known)}")
    if "models" in requires and "not_models" in requires:
        app.error(f"{where}: either models, only these, or not_models, all except these")
    app.requires = requires


def check_translations(app, schema):
    """`translations`: {language: {"description": ..., "config": {setting: {"label": ..., "options": {value: text}}}}}."""
    where, texts = "translations", schema.get("translations", {})
    if not isinstance(texts, dict):
        return app.error(f"{where} must be an object with a part for each language")
    settings = schema.get("config", {})

    def text(value, place, most=400):
        if not isinstance(value, str) or not value.strip() or len(value) > most:
            app.error(f"{place} must be a text of at most {most} characters")

    for code, part in texts.items():
        if not re.fullmatch(r"[a-z]{2}(-[a-z]{2,8})?", code):
            app.error(f'{where}: "{code}" is not a language code like de or pt')
        if not isinstance(part, dict) or set(part) - {"description", "config"} or not isinstance(part.get("config", {}), dict):
            app.error(f"{where}.{code} can have description and config")
            continue
        if "description" in part:
            text(part["description"], f"{where}.{code}.description", 200)
            app.descriptions[code] = part["description"]
        for key, t in part.get("config", {}).items():
            place = f"{where}.{code}.config.{key}"
            if key not in settings:
                app.error(f"{place}: there is no such setting")
            elif not isinstance(t, dict) or set(t) - {"label", "data_description", "placeholder", "pattern_message", "options"}:
                app.error(f"{place} can have label, data_description, placeholder, pattern_message and options")
            else:
                for k, v in t.items():
                    if k != "options":
                        text(v, f"{place}.{k}")
                        continue
                    known = settings[key].get("options") or settings[key].get("enum") or []
                    known = {str(o.get("value") if isinstance(o, dict) else o) for o in known}
                    if not isinstance(v, dict) or set(v) - known:
                        app.error(f"{place}.options must have the values of the setting's options on the left, and their names on the right")
                    else:
                        for value, name in v.items():
                            text(name, f"{place}.options.{value}", 100)


def runs_as(app):
    """The user the app's service runs as; None for an app without a service. Hubs point it out when it is root."""
    openrc = app.files.get("control/openrc")
    if openrc is None:
        return None
    user = re.search(rb"""^[ \t]*(?:export[ \t]+)?command_user=["']?([a-z_][a-z0-9_-]{0,31})["':\s]""", openrc + b"\n", re.M)
    return user.group(1).decode() if user else "root"


def icon_kind(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return "svg" if re.match(rb"\s*(<\?xml[^>]*>\s*)?(<!--.*?-->\s*)*<svg[\s>]", data, re.S) else None


def check_scripts(app):
    shell = shutil.which("sh")
    for n in (*SCRIPTS, "openrc"):
        data = app.files.get(f"control/{n}")
        if data is None:
            continue
        right = (b"#!/sbin/openrc-run",) if n == "openrc" else (b"#!/bin/sh", b"#! /bin/sh")
        if data.split(b"\n", 1)[0].strip() not in right:
            app.error(f"control/{n}: the first line must be {right[0].decode()}")
        if b"\r" in data:
            app.error(f"control/{n} has Windows line ends: the hub cannot run it")
        elif shell:
            # -n: read the script, run nothing
            r = subprocess.run([shell, "-n"], input=data, capture_output=True, timeout=20)
            if r.returncode != 0:
                app.error(f"control/{n} is not a valid shell script: {r.stderr.decode(errors='replace').strip()[-200:]}")
    for n in ("postinst", "prerm", "postrm"):
        if f"control/{n}" not in app.files:
            app.error(f"control/{n} is missing")


def check_files(app):
    if not any(p.startswith("app/") for p in app.files):
        app.error("app/ is missing or empty: it holds the app's files")
    seen = {}
    for p, data in app.files.items():
        parts = p.split("/")
        if len(p) > 200 or not all(PATH_PART.fullmatch(x) and x not in (".", "..") for x in parts):
            app.error(f"{p!r}: use plain file names: letters, digits, dots, dashes")
        if parts[0] == "control" and (len(parts) != 2 or parts[1] not in CONTROL_FILES):
            app.error(f"{p}: not a file the hub knows; allowed in control/: {', '.join(sorted(CONTROL_FILES))}")
        if seen.setdefault(p.lower(), p) != p:
            app.error(f"{p} and {seen[p.lower()]} differ only in upper and lower case")
        if data.startswith(b"version https://git-lfs"):
            app.error(f"{p} is only a pointer to Git LFS: commit the file itself")
    for line in app.files.get("control/conffiles", b"").decode("utf-8", "replace").split():
        if not inside(line, f"/opt/{app.name}"):
            app.error(f"control/conffiles: {line} is not inside /opt/{app.name}")


def find_places(app):
    """Places worth a look. Not faults."""
    for p, data in sorted(app.files.items()):
        if p.split("/")[0] not in ("app", "control") or p.endswith(".md"):
            continue
        if data.startswith(b"\x7fELF"):
            app.look.append(f"`{p}`: a compiled program; where is its source, and how was it built?")
        if b"\0" in data[:8000]:
            continue
        lines = data.split(b"\n")
        for number, line in enumerate(lines, 1):
            if line.lstrip().startswith((b"#", b"//")):
                continue
            for what, rule in LOOK_AT:
                if rule.search(line):
                    text = line.strip()[:110].decode("utf-8", "replace").replace("`", "'")
                    app.look.append(f"`{p}:{number}` {what}: `{text}`")
        if max(map(len, lines)) > 2000:
            app.look.append(f"`{p}`: very long lines; packed code cannot be read")
    if not app.icon:
        app.look.append("`control/schema.json`: no icon, so the hub shows the first letter of the name")
    if runs_as(app) == "root":
        app.look.append("`control/openrc`: the app runs as root, and hubs say so on its card; does it have to?")


def check_app(app, listed, reserved):
    if app.name in {*reserved["packages"], *reserved["base"]} or app.name.startswith(tuple(reserved["prefixes"])):
        app.error(f'the name "{app.name}" belongs to the hub or to one of SMLIGHT\'s apps')
    check_control(app, listed, reserved)
    check_schema(app, reserved)
    check_scripts(app)
    check_files(app)
    find_places(app)

def check_ports(apps):
    by_port = {}
    for a in apps:
        if a.port and by_port.setdefault(a.port, a) is not a:
            a.error(f"port {a.port} is already used by {by_port[a.port].name}")


# ---------------------------------------------------------------- the package

def tar_gz(entries, mtime):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
        made = set()
        for path, data, mode in entries:
            parts = path.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                folder = "/".join(parts[:i])
                if folder not in made:
                    made.add(folder)
                    t = tarfile.TarInfo(folder + "/")
                    t.type, t.mode, t.mtime = tarfile.DIRTYPE, 0o755, mtime
                    tar.addfile(t)
            t = tarfile.TarInfo(path)
            t.size, t.mode, t.mtime = len(data), mode, mtime
            tar.addfile(t, io.BytesIO(data))
    return gzip.compress(raw.getvalue(), 9, mtime=0)


def ar(members, mtime):
    out = b"!<arch>\n"
    for name, data in members:
        out += b"%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (name.encode() + b"/", mtime, 0, 0, b"100644", len(data))
        out += data + (b"\n" if len(data) % 2 else b"")
    return out


def package(app):
    control = {p.split("/", 1)[1]: d for p, d in app.files.items() if p.startswith("control/")}
    control["control"] = "".join(f"{k}: {v}\n" for k, v in app.control.items()).encode()
    runs = {*SCRIPTS, "openrc"}
    c = [(f"./{n}", control[n], 0o755 if n in runs else 0o644) for n in sorted(control)]
    d = []
    for p in sorted(p for p in app.files if p.startswith("app/")):
        starts = app.files[p].startswith((b"#!", b"\x7fELF"))
        d.append((f"./opt/{app.name}/{p[len('app/'):]}", app.files[p], 0o755 if starts else 0o644))
    parts = [("debian-binary", b"2.0\n"), ("control.tar.gz", tar_gz(c, app.mtime)), ("data.tar.gz", tar_gz(d, app.mtime))]
    return ar(parts, app.mtime)


def file_name(app):
    return f"{app.name}_{app.control['Version']}_{app.control['Architecture']}.ipk"


def write(folder, name, data):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), "wb") as f:
        f.write(data)


# ---------------------------------------------------------------- what the hubs read

COUNTS = ("stars", "forks", "downloads")


def icon_name(app):
    """Named by its content: whoever has the file never has to ask again."""
    return app.icon and f"icons/{app.name}-{hashlib.sha256(app.icon).hexdigest()[:12]}.{icon_kind(app.icon)}"



def described(app, data, before):
    """An app as the hubs read it. `releases` has the newest first; a hub takes the first one that fits it."""
    c, r = app.control, app.release
    this = {
        "version": c["Version"], "url": r["url"], "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "architecture": c["Architecture"], "depends": c.get("Depends") or None, "required_os": c["Required-OS-Version"],
        "requires": app.requires or None, "runs_as": runs_as(app), "port": app.port, "changed": r["changed"],
    }
    return {
        "name": app.name, "description": c["Description"], "descriptions": app.descriptions, "category": app.entry["category"], "author": r["author"],
        "license": r["license"], "repository": app.entry["repository"], "icon": icon_name(app),
        **{k: r[k] for k in (*COUNTS, "updated")}, "releases": [this, *older(this, before["releases"] if before else [], r["there"])],
    }


def older(newest_, releases, there):
    """The releases before that some hub still needs: they are for other hubs than every newer one."""
    def for_hubs(r):
        return json.dumps([r["required_os"], r["requires"]], sort_keys=True)
    kept, seen = [], {for_hubs(newest_)}
    for r in releases:
        if r["url"] in there and r["url"] != newest_["url"] and for_hubs(r) not in seen and len(kept) < MAX_OLDER:
            seen.add(for_hubs(r))
            kept.append(r)
    return kept


def look_at(app, answer, listed, reserved, load):
    """Everything about one app: its release, its package, its form. Answers the package."""
    if isinstance(answer, Exception):
        raise answer
    app.release = answer
    data = load(app.release["url"])
    app.files = unpack(data, app.name)
    check_app(app, listed, reserved)
    if app.control.get("Version") and app.release["file"] != file_name(app):
        app.error(f"the file must be called {file_name(app)}, as tools/apps.py package names it, not {app.release['file']}")
    return data


def look_up(entries, previous, api=github, load=download, now=None, withdrawn=None):
    """The newest release of every app, and what was noticed.

    A release that does not fit is left out, and the hubs keep the one before. Stars, forks and downloads are renewed once
    a day: they alone are no reason to publish the list every time. The third answer are the icons that are new.
    """
    reserved, withdrawn, now = load_reserved(), withdrawn or {}, now or datetime.datetime.now(datetime.timezone.utc)
    old = {a["name"]: a for a in previous.get("apps", [])}
    counted = previous.get("counted")
    count = not counted or now - datetime.datetime.fromisoformat(counted) >= datetime.timedelta(hours=23)
    listed = [e["name"] for e, errors in entries.values() if not errors]
    answers = newest([e for e, errors in entries.values() if not errors], api)
    found, notes, icons = [], [], {}
    for file_name_, (entry, errors) in entries.items():
        if errors:
            notes.append(f"{file_name_}: {'; '.join(errors)}")
            continue
        name = entry["name"]
        if name in withdrawn:
            notes.append(f"{name}: withdrawn; left out")
            continue
        before = old.get(name)
        if before and before["repository"] != entry["repository"]:
            before = None
        app, data = App(entry), b""
        try:
            r = answers[name]
            if before and isinstance(r, dict) and (before["releases"][0]["url"], before["releases"][0]["changed"]) == (r["url"], r["changed"]):
                first, *rest = before["releases"]
                renewed = {"category": entry["category"], "license": r["license"], "releases": [first, *older(first, rest, r["there"])]}
                found.append({**before, **renewed, **({k: r[k] for k in COUNTS} if count else {})})
                continue
            data = look_at(app, r, listed, reserved, load)
        except Gone as e:
            notes.append(f"{name}: {e}; left out")
            continue
        except Stop as e:
            app.error(str(e))
        taken = next((a["name"] for a in found if app.port and app.port in [r["port"] for r in a["releases"]]), None)
        if taken:
            app.error(f"port {app.port} is already used by {taken}")
        if not app.errors and before and compare_versions(app.control["Version"], before["releases"][0]["version"]) <= 0:
            app.error(f"a new release, but its version {app.control['Version']} is not higher than {before['releases'][0]['version']}")
        if app.errors:
            notes.append(f"{name}: {'; '.join(app.errors)}; {'the release before stays' if before else 'left out'}")
            if before:
                found.append(before)
        else:
            found.append(described(app, data, before))
            if app.icon:
                icons[icon_name(app)] = app.icon
            notes.append(f"{name}: {before['releases'][0]['version'] if before else 'new'} -> {app.control['Version']}")
    return {"format": LIST_FORMAT, "counted": now.isoformat(timespec="seconds") if count else counted, "withdrawn": withdrawn,
            "languages": sorted({code for a in found for code in a.get("descriptions", {})}), "apps": found}, notes, icons


def write_site(catalog, icons, out, live=None, load=download):
    """catalog.json for the Community tab, the descriptions in other languages, one small file an app for its page and for
    the update check of hubs that have it, and the icons.

    The site is published as a whole, so the icons that did not change are taken from the live one.
    """
    def as_json(value):
        return (json.dumps(value, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    wanted_ = {a["icon"] for a in catalog["apps"] if a["icon"]}
    old = sorted(wanted_ - set(icons))
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        icons = {**icons, **dict(zip(old, pool.map(lambda i: load(f"{live}/{i}"), old)))}
    for a in catalog["apps"]:
        write(os.path.join(out, "apps"), f"{a['name']}.json", as_json({"format": LIST_FORMAT, "app": a}))
    for name, w in catalog["withdrawn"].items():
        write(os.path.join(out, "apps"), f"{name}.json", as_json({"format": LIST_FORMAT, "withdrawn": {"name": name, **w}}))
    for i in wanted_:
        write(os.path.join(out, "icons"), i.split("/")[1], icons[i])
    for code in catalog["languages"]:
        texts = {a["name"]: a["descriptions"][code] for a in catalog["apps"] if code in a["descriptions"]}
        write(os.path.join(out, "i18n"), f"{code}.json", as_json({"format": LIST_FORMAT, "descriptions": texts}))
    short = [{k: v for k, v in a.items() if k != "descriptions"} for a in catalog["apps"]]
    write(out, "catalog.json", as_json({**catalog, "apps": short}))


def read_site(live, load=download):
    """The list as it is live, put together again."""
    text = load(f"{live}/catalog.json", missing=True)
    if not text:
        return {}
    catalog = json.loads(text)
    for a in catalog["apps"]:
        a["descriptions"] = {}
    for code in catalog.get("languages", []):
        texts = json.loads(load(f"{live}/i18n/{code}.json"))["descriptions"]
        for a in catalog["apps"]:
            if a["name"] in texts:
                a["descriptions"][code] = texts[a["name"]]
    return catalog


def site_command(out, live):
    out, live = os.path.join(out, f"v{LIST_FORMAT}"), live and f"{live}/v{LIST_FORMAT}"
    previous = read_site(live) if live else {}
    catalog, notes, icons = look_up(read_list(), previous, withdrawn=read_withdrawn())
    changed = catalog != previous
    if changed:
        write_site(catalog, icons, out, live)
    show_text("\n".join(f"- {n}" for n in notes) or "No app changed.")
    print(f"{len(catalog['apps'])} apps, {'written to ' + out if changed else 'nothing to publish'}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")
    return 0


# ---------------------------------------------------------------- the commands

def collect(base=None):
    """The apps of the list at their newest version; with a base, only those that differ from it."""
    reserved, entries, withdrawn = load_reserved(), read_list(), read_withdrawn()
    before = {n: e for n, (e, _) in read_list(base).items() if e} if base else {}
    listed = [e["name"] for e, _ in entries.values() if e and isinstance(e.get("name"), str)]
    apps = []
    for n, (entry, errors) in entries.items():
        if base and entry and before.get(n) == entry:
            continue
        app = App(entry or {"name": n.removesuffix(".json")})
        app.errors += errors
        apps.append(app)
        if errors:
            continue
        try:
            look_at(app, newest([entry])[entry["name"]], listed, reserved, download)
        except (Stop, Gone) as e:
            app.error(str(e))
        if app.name in withdrawn:
            app.error("this name was withdrawn: withdrawn.json says why")
    check_ports(apps)
    return apps


def report(apps):
    lines = []
    for a in apps:
        e, c = a.entry, a.control
        lines.append(f"## {a.name} {c.get('Version', '')}\n")
        if c:
            lines.append(f"{c.get('Description', '')}\n\n[Source]({e['repository']}), port {a.port or 'none'}\n")
        lines += [f"- ❌ {x}" for x in a.errors] or ["- ✅ The form is right: files, version, port. Nobody looked at what the app does."]
        if a.look:
            lines.append("\n**Worth a look.** These are not faults.\n")
            lines += [f"- {x}" for x in a.look[:60]]
            if len(a.look) > 60:
                lines.append(f"- and {len(a.look) - 60} more")
        if a.files:
            lines.append("\n<details><summary>Files</summary>\n")
            lines += [f"- `{p}` {len(d)} bytes" for p, d in sorted(a.files.items())]
            lines.append("\n</details>")
        lines.append("")
    return "\n".join(lines) or "No app was changed.\n"


def show_text(text):
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)


def show(apps):
    show_text(report(apps))


def complete_schema(app, files):
    """Into the package's schema.json go the number of its format and the files translations/<language>.json."""
    try:
        schema = json.loads(files["control/schema.json"])
        texts = dict(schema.get("translations", {}))
    except (KeyError, ValueError, TypeError, AttributeError):
        return  # the check says what is wrong with it
    for p in sorted(p for p in files if p.startswith("translations/")):
        code = re.fullmatch(r"translations/([a-z-]+)\.json", p)
        if not code:
            app.error(f"{p}: the files in translations/ are called by their language, like translations/de.json")
            continue
        if code.group(1) in texts:
            app.error(f"{p}: this language is in control/schema.json already")
        try:
            texts[code.group(1)] = json.loads(files[p])
        except ValueError as e:
            app.error(f"{p} is not valid JSON: {e}")
    if texts:
        schema["translations"] = texts
    app.files["control/schema.json"] = (json.dumps({"schema": SCHEMA, **schema}, indent=2, ensure_ascii=False) + "\n").encode()


def package_command(path, out):
    files, mtime = read_folder(path)
    control, _ = parse_control(files.get("control/control", b""))
    app = App({"name": control.get("Package", "?"), "repository": control.get("Homepage", "")})
    app.mtime = mtime
    has_license = any(LICENSE_FILE.match(p) for p in files)
    if "control/CHANGELOG.md" not in files and "CHANGELOG.md" in files:
        files["control/CHANGELOG.md"] = files["CHANGELOG.md"]  # the hub shows it on the app's page
    app.files = {p: d for p, d in files.items() if p.startswith(("app/", "control/"))}
    # what is the same for every app is written here
    for field, value in (("Section", "community"), ("Priority", "optional")):
        if control and field not in control:
            app.files["control/control"] = app.files["control/control"].rstrip(b"\n") + f"\n{field}: {value}\n".encode()
    complete_schema(app, files)
    if not NAME.fullmatch(app.name):
        app.error("control/control: Package must be lower case letters, digits and single dashes")
    if not REPOSITORY.fullmatch(app.entry["repository"]):
        app.error("control/control: Homepage must be https://github.com/<account>/<repository>")
    if not has_license:
        app.error("the folder has no LICENSE file")
    check_app(app, [app.name], load_reserved())
    show([app])
    if app.errors:
        return 1
    write(out, file_name(app), package(app))
    print(f"Made: {os.path.join(out, file_name(app))}")
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    f = sub.add_parser("package")
    f.add_argument("path")
    f.add_argument("--out", default="out")
    sub.add_parser("check").add_argument("--base")
    b = sub.add_parser("site")
    b.add_argument("--out", required=True)
    b.add_argument("--live")
    args = p.parse_args(argv)
    try:
        if args.command == "package":
            return package_command(args.path, args.out)
        if args.command == "check":
            apps = collect(args.base)
            show(apps)
            return 1 if any(a.errors for a in apps) else 0
        return site_command(args.out, args.live)
    except Stop as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
