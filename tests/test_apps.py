"""Tests of tools/apps.py: python3 -m unittest discover tests"""

import io
import contextlib
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import apps  # noqa: E402

RESERVED = apps.load_reserved()


def example(name="my-app", **changes):
    """The example app, with files changed (None: taken away). Keys: control_postinst for control/postinst."""
    files, _ = apps.read_folder(os.path.join(ROOT, "example"))
    files["control/control"] += b"Section: community\n"
    made = apps.App({})
    apps.complete_schema(made, files)
    files = {p: d.replace(b"you/my-app", b"someone/my-app") for p, d in {**files, **made.files}.items() if p.startswith(("app/", "control/"))}
    if name != "my-app":
        files = {p: d.replace(b"my-app", name.encode()) for p, d in files.items()}
    for path, data in changes.items():
        path = path.replace("__", ".").replace("_", "/", 1)
        if data is None:
            files.pop(path)
        else:
            files[path] = data
    app = apps.App({"name": name, "repository": f"https://github.com/someone/{name}", "category": "tools"})
    app.files, app.mtime = files, 1_790_000_000
    return app


def control(**fields):
    base = {"Package": "my-app", "Version": "1.0.0-1", "Architecture": "all", "Maintainer": "someone",
            "Homepage": "https://github.com/someone/my-app", "Section": "community", "Description": "An example",
            "Required-OS-Version": "1.0.0"}
    base.update({k.replace("_", "-"): v for k, v in fields.items()})
    return "".join(f"{k}: {v}\n" for k, v in base.items() if v is not None).encode()


def schema(**system):
    return json.dumps({"system": system}).encode()


def errors(app, listed=("my-app",)):
    apps.check_app(app, list(listed), RESERVED)
    return app.errors


def packed(app):
    """The app as the author's release has it."""
    app.control = app.control or apps.parse_control(app.files["control/control"])[0]
    return apps.package(app)


def raw(members, folder="./opt/my-app/"):
    """A package whose data.tar.gz has exactly these members: (name, type, content)."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, kind, data in members:
            t = tarfile.TarInfo(name)
            t.type, t.size, t.linkname = kind, len(data), "/etc/passwd" if kind == tarfile.SYMTYPE else ""
            tar.addfile(t, io.BytesIO(data))
    control_ = apps.tar_gz([("./control", control(), 0o644)], 0)
    return apps.ar([("debian-binary", b"2.0\n"), ("control.tar.gz", control_), ("data.tar.gz", out.getvalue())], 0)


class Good(unittest.TestCase):
    def test_the_example_passes(self):
        app = example()
        self.assertEqual(errors(app), [])
        self.assertEqual(app.port, 8190)

    def test_the_package(self):
        app = example(app_static="".encode())
        self.assertEqual(errors(app), [])
        data = apps.package(app)
        again = apps.unpack(data, "my-app")
        self.assertEqual(again.pop("control/control").split(b"\n")[0], b"Package: my-app")
        self.assertEqual(again, {p: d for p, d in app.files.items() if p != "control/control"})
        self.assertEqual(data, apps.package(app), "the same files give the same package")
        with tarfile.open(fileobj=io.BytesIO(data[data.index(b"data.tar.gz/") + 60 :]), mode="r:gz") as tar:
            modes = {m.name: (m.mode, m.uid, m.gid) for m in tar}
        self.assertEqual(modes["./opt/my-app/server.py"], (0o755, 0, 0))
        self.assertEqual(modes["./opt/my-app/index.html"], (0o644, 0, 0))

    def test_translations(self):
        def with_(translations):
            s = {"system": {"config_sources": [{"name": "my-app", "provider": "json", "path": "/opt/my-app/data/c.json"}]}, "translations": translations,
                 "config": {"mode": {"type": "enum", "options": ["fast", {"value": 2, "label": "Slow"}], "path": "mode"}}}
            return example(control_schema__json=json.dumps(s).encode())
        app = with_({"de": {"description": "Ein Beispiel", "config": {"mode": {"label": "Modus", "options": {"fast": "Schnell", "2": "Langsam"}}}}, "pt": {}})
        self.assertEqual(errors(app), [])
        self.assertEqual(app.descriptions, {"de": "Ein Beispiel"})
        for bad in ([], {"German": {}}, {"de": "x"}, {"de": {"title": "x"}}, {"de": {"description": ""}}, {"de": {"config": {"other": {"label": "x"}}}},
                    {"de": {"config": {"mode": {"default": "x"}}}}, {"de": {"config": {"mode": {"options": {"slow": "x"}}}}}, {"de": {"config": {"mode": {"label": 5}}}}):
            self.assertTrue(any("translations" in e for e in errors(with_(bad))), bad)

    def test_the_user_it_runs_as(self):
        self.assertEqual(apps.runs_as(example()), "smlight")
        for text, user in {"command_user=smlight": "smlight", "\tcommand_user='nobody:nogroup'": "nobody", "# command_user=smlight": "root",
                           "command_user=$USER": "root", "command_user=root": "root", "": "root"}.items():
            self.assertEqual(apps.runs_as(example(control_openrc=f"#!/sbin/openrc-run\n{text}\n".encode())), user, text)
        self.assertIsNone(apps.runs_as(example(control_openrc=None)))

    def test_the_command_for_authors(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, out = os.path.join(tmp, "my-app"), os.path.join(tmp, "out")
            shutil.copytree(os.path.join(ROOT, "example"), folder)
            self.assertEqual(self.run_tool("package", folder, "--out", out), 1, "no LICENSE file")
            with open(os.path.join(folder, "LICENSE"), "w", encoding="utf-8") as f:
                f.write("MIT License\n")
            self.assertEqual(self.run_tool("package", folder, "--out", out), 0)
            self.assertEqual(os.listdir(out), ["my-app_1.0.0-1_all.ipk"])
            with open(os.path.join(out, "my-app_1.0.0-1_all.ipk"), "rb") as f:
                files = apps.unpack(f.read(), "my-app")
            self.assertIn("control/CHANGELOG.md", files, "taken from the top of the folder")
            self.assertIn(b"Section: community\n", files["control/control"])
            schema = json.loads(files["control/schema.json"])
            self.assertEqual((schema["schema"], schema["translations"]["de"]["config"]["title"]["label"]), (1, "Titel"), "from translations/de.json")
            for name, text in {"German.json": "{}", "fr.json": "{", "it.json": '{"config": {"nothing": {}}}'}.items():
                with open(os.path.join(folder, "translations", name), "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(self.run_tool("package", folder, "--out", out), 1, name)
                os.remove(os.path.join(folder, "translations", name))

    def run_tool(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return apps.main(list(args))

    def test_compiled_programs_and_root_are_pointed_out(self):
        app = example(app_tool=b"\x7fELF\x02\0\0", control_openrc=b"#!/sbin/openrc-run\ncommand=/opt/my-app/tool\n")
        self.assertEqual(errors(app), [])
        self.assertTrue(any("compiled program" in x for x in app.look), app.look)
        self.assertFalse(any("no icon" in x for x in app.look), app.look)
        self.assertTrue(any("the app runs as root" in x for x in app.look), app.look)


class Bad(unittest.TestCase):
    def refused(self, text, app, **kw):
        found = errors(app, **kw)
        self.assertTrue(any(text in e for e in found), f"{text!r} is not in {found}")

    def test_names_of_the_hub(self):
        for name in ("zigbee2mqtt", "smhub-services", "smhub-anything", "python3", "nodejs"):
            self.refused("belongs to the hub", example(name))

    def test_control(self):
        self.refused("Version is missing", example(control_control=control(Version=None)))
        self.refused("must look like 1.2.3-1", example(control_control=control(Version="1.0")))
        self.refused("must look like 1.2.3-1", example(control_control=control(Version="1.0.0-1~dev1")))
        self.refused('the list says "my-app"', example(control_control=control(Package="other")))
        self.refused("Architecture", example(control_control=control(Architecture="amd64")))
        self.refused("in no channel", example(control_control=control(Depends="python3, left-pad")))
        # fields that could push another package off the hub or stand in for it
        for field in ("Provides", "Replaces", "Conflicts", "Essential", "Pre_Depends"):
            self.refused("is not allowed", example(control_control=control(**{field: "zigbee2mqtt"})))
        self.refused("is there twice", example(control_control=control() + b"Package: zigbee2mqtt\n"))
        self.refused("Field: value", example(control_control=control() + b" Package: zigbee2mqtt\n"))
        self.assertEqual(errors(example(control_control=control(Depends="python3, nodejs (>= 22.0.0)"))), [])

    def test_schema(self):
        self.refused("schema.json is missing", example(control_schema__json=None))
        self.refused("must be a JSON object", example(control_schema__json=b"{"))
        self.refused("must be a JSON object", example(control_schema__json=b"[]"))
        self.refused("the number of this format", example(control_schema__json=json.dumps({"schema": 2, "system": {}}).encode()))
        self.refused("port 8080 is used", example(control_schema__json=schema(iframe_port={"default": 8080})))
        for port in (80, 28190, "8190", True):
            self.refused("iframe_port must be", example(control_schema__json=schema(iframe_port={"default": port})))
        for folder in ("/", "/opt", "/opt/my-app", "/opt/my-app/", "/opt/my-app/..", "/opt/my-app/../zigbee2mqtt/data",
                       "/opt/zigbee2mqtt/data", "/opt/my-app-2/data", "data"):
            self.refused("data_dir must be inside", example(control_schema__json=schema(data_dir={"default": folder})))
        for path in ("/etc/shadow", "/opt/my-app/../../etc/shadow", None):
            self.refused("config_sources", example(control_schema__json=schema(config_sources=[{"name": "x", "path": path}])))
        self.refused("the icon", example(control_schema__json=schema(icons={"icon": "../../../etc/shadow"})))
        for icon, text in {"PNG": "SVG or PNG", "<svg>" + "x" * 33000: "32 kB at most", "<svg onload='x()'/>": "plain drawing",
                           "<svg><script/></svg>": "plain drawing", "<svg><image href='https://example.com/x'/></svg>": "plain drawing"}.items():
            self.refused(text, example(app_icon__svg=icon.encode()))
        self.refused("icons must be", example(control_schema__json=schema(icons="icon.svg")))
        self.refused("settings need a path", example(control_schema__json=json.dumps({"system": {}, "config": {"a": {"type": "string"}}}).encode()))
        self.refused("the service must be called", example(control_schema__json=schema(service={"default": True, "name": "sshd"})))

    def test_requires(self):
        def needs(**requires):
            return example(control_schema__json=json.dumps({"system": {}, "requires": requires}).encode())
        app = needs(hub={"oldest": "2.3.0"}, board={"oldest": "0.97", "newest": "1.01"}, os={"newest": "1.9"}, models=["essential", "premium"], features=["ambient_light"])
        self.assertEqual(errors(app), [])
        self.assertEqual(app.requires["features"], ["ambient_light"])
        self.assertEqual(errors(needs(not_models=["nano", "nanomr"])), [])
        for bad in ({"hub": "2.3.0"}, {"hub": {}}, {"hub": {"oldest": 2}}, {"hub": {"min": "2.3.0"}}, {"board": {"oldest": "1"}}, {"os": {"oldest": "1.0.3"}}, {"models": ["pro"]}, {"models": "nano"}, {"features": ["lamp"]}, {"not_models": ["pro"]}, {"models": ["nano"], "not_models": ["nanomr"]}, {"features": []}, {"tools": []}):
            self.refused("control/schema.json: requires", needs(**bad))

    def test_scripts(self):
        self.refused("Windows line ends", example(control_postinst=b"#!/bin/sh\r\nexit 0\r\n"))
        self.refused("the first line must be", example(control_postinst=b"exit 0\n"))
        self.refused("not a valid shell script", example(control_postinst=b"#!/bin/sh\nif true\n"))
        self.refused("control/prerm is missing", example(control_prerm=None))
        self.refused("control/openrc is missing", example(control_openrc=None))

    def test_files(self):
        self.refused("Homepage must be", example(control_control=control(Homepage="https://github.com/someone/other")))
        self.refused("Section must be", example(control_control=control(Section=None)))
        self.refused("not a file the hub knows", example(control_extra=b"x"))
        self.refused("plain file names", example(**{"app_a\nb": b"x"}))
        self.refused("upper and lower case", example(app_Server__py=b"x"))
        self.refused("Git LFS", example(app_big=b"version https://git-lfs.github.com/spec/v1\n"))
        self.refused("is not inside /opt/my-app", example(control_conffiles=b"/etc/passwd\n"))

    def test_packages_from_elsewhere(self):
        good = ("./opt/my-app/server.py", tarfile.REGTYPE, b"x")
        self.assertEqual(sorted(apps.unpack(raw([("./opt", tarfile.DIRTYPE, b""), good]), "my-app")), ["app/server.py", "control/control"])
        for text, bad in {
            "/etc/cron.d/x": ("./etc/cron.d/x", tarfile.REGTYPE, b"x"),
            "/opt/my-app-2/x": ("./opt/my-app-2/x", tarfile.REGTYPE, b"x"),
            "/opt/zigbee2mqtt": ("./opt/zigbee2mqtt", tarfile.DIRTYPE, b""),
            "links": ("./opt/my-app/link", tarfile.SYMTYPE, b""),
        }.items():
            with self.assertRaisesRegex(apps.Stop, text):
                apps.unpack(raw([good, bad]), "my-app")
        up = apps.App({"name": "my-app", "repository": "https://github.com/someone/my-app", "category": "tools"})
        up.files = apps.unpack(raw([good, ("./opt/my-app/../../etc/x", tarfile.REGTYPE, b"x")]), "my-app")
        self.assertTrue(any("plain file names" in e for e in errors(up)), up.errors)
        for broken in (b"", b"PK\3\4", b"!<arch>\n", packed(example())[:300], b"!<arch>\n" + b"x" * 80):
            with self.assertRaises(apps.Stop):
                apps.unpack(broken, "my-app")

    def test_two_apps_on_one_port(self):
        a, b = example(), example("other-app")
        for app in (a, b):
            errors(app, listed=("my-app", "other-app"))
        apps.check_ports([a, b])
        self.assertEqual((a.errors, b.errors), ([], ["port 8190 is already used by my-app"]))


class TheList(unittest.TestCase):
    def entry(self, file_name="my-app.json", **changes):
        e = {"name": "my-app", "repository": "https://github.com/someone/my-app", "category": "tools"}
        e.update(changes)
        return apps.read_entry(file_name, json.dumps({k: v for k, v in e.items() if v is not None}))[1]

    def test_entries(self):
        self.assertEqual(self.entry(), [])
        self.assertTrue(self.entry(file_name="other.json"))
        bad = {
            "category": ("games", None, 5),
            "name": ("My-App", "my--app", "../x", "x" * 41, None),
            "repository": ("http://github.com/a/b", "https://example.com/a/b", "https://github.com/a/b/../c",
                           "ext::sh -c x", "https://github.com/a/b --upload-pack=x", "https://user:x@github.com/a/b"),
            "extra": ("x",),
        }
        for key, values in bad.items():
            for v in values:
                self.assertTrue(self.entry(**{key: v}), (key, v))

    def test_every_entry_of_the_list_can_be_read(self):
        for name, (_, found) in apps.read_list().items():
            self.assertEqual(found, [], name)


class Versions(unittest.TestCase):
    def test_order(self):
        rising = ["0.9-1", "1.0.0-1", "1.0.0-2", "1.0.0-10", "1.0.1-1", "1.2.0-1", "1.10.0-1", "1.10.0a-1", "2.0-1"]
        for i, a in enumerate(rising):
            for j, b in enumerate(rising):
                self.assertEqual(apps.compare_versions(a, b), (i > j) - (i < j), (a, b))
        self.assertEqual(apps.compare_versions("1.0~rc1-1", "1.0-1"), -1)


class Catalog(unittest.TestCase):
    """What the hubs read, against a stand-in for GitHub."""

    def setUp(self):
        self.info = {"isArchived": False, "isPrivate": False, "licenseInfo": {"spdxId": "MIT"}, "stargazerCount": 3, "forkCount": 1}
        self.releases, self.files, self.loaded = [], {}, 0
        self.now = datetime.datetime(2026, 12, 20, 12, tzinfo=datetime.timezone.utc)
        self.down = False
        self.release("1.0.0-1", downloads=5)

    def release(self, version, downloads=0, name=None, **changes):
        data = packed(example(control_control=control(Version=version), **changes))
        file = name or f"my-app_{version}_all.ipk"
        tag = f"v{version}"
        self.files[f"https://github.com/someone/my-app/releases/download/{tag}/{file}"] = data
        asset = {"name": file, "downloadCount": downloads, "updatedAt": f"2026-12-{10 + len(self.releases)}T00:00:00Z"}
        self.releases.insert(0, {"tagName": tag, "publishedAt": "2026-12-19T22:00:00Z", "releaseAssets": {"nodes": [None, {"name": "notes.txt", "downloadCount": 99}, asset]}})

    def api(self, question):
        if self.down:
            raise apps.Stop("GitHub does not answer")
        if not self.info:
            return {"data": {"a0": None}, "errors": [{"type": "NOT_FOUND", "path": ["a0"], "message": "Could not resolve"}]}
        return {"data": {"a0": {**self.info, "latestRelease": (self.releases or [None])[0], "releases": {"nodes": self.releases}}}}

    def load(self, url):
        self.loaded += 1
        return self.files[url]

    def look_up(self, previous=None, withdrawn=None):
        entry = {"name": "my-app", "repository": "https://github.com/someone/my-app", "category": "tools"}
        return apps.look_up({"my-app.json": (entry, [])}, previous or {}, self.api, self.load, self.now, withdrawn)

    def test_the_newest_release(self):
        first, *_ = self.look_up()
        a = first["apps"][0]
        r = a["releases"][0]
        self.assertEqual((r["version"], a["author"], a["license"], a["category"], r["port"], a["stars"], a["forks"], a["downloads"], r["depends"]),
                         ("1.0.0-1", "someone", "MIT", "tools", 8190, 3, 1, 5, None))
        self.assertEqual(r["url"], "https://github.com/someone/my-app/releases/download/v1.0.0-1/my-app_1.0.0-1_all.ipk")
        self.assertEqual((r["size"], r["sha256"]), (len(self.files[r["url"]]), hashlib.sha256(self.files[r["url"]]).hexdigest()))
        self.release("1.1.0-1", downloads=2)
        second, notes, _ = self.look_up(first)
        a = second["apps"][0]
        self.assertEqual(([r["version"] for r in a["releases"]], a["downloads"], notes), (["1.1.0-1"], 7, ["my-app: 1.0.0-1 -> 1.1.0-1"]))

    def test_an_older_release_stays_for_the_hubs_that_need_it(self):
        def requires(**r):
            return json.dumps({"system": {}, "requires": r}).encode() if r else json.dumps({"system": {}}).encode()
        def versions(catalog):
            return [r["version"] for r in catalog["apps"][0]["releases"]]
        c = None
        for version, needs, want in (
            ("1.0.0-1", {}, ["1.0.0-1"]),
            ("1.1.0-1", {"board": {"newest": "1.01"}}, ["1.1.0-1", "1.0.0-1"]),
            ("1.2.0-1", {"board": {"newest": "1.01"}}, ["1.2.0-1", "1.0.0-1"]),
            ("2.0.0-1", {"board": {"oldest": "2.00"}}, ["2.0.0-1", "1.2.0-1", "1.0.0-1"]),
        ):
            self.release(version, control_schema__json=requires(**needs))
            if version == "1.0.0-1":
                self.releases.pop()
            c, *_ = self.look_up(c)
            self.assertEqual(versions(c), want)
        # the author deletes an old release
        self.releases = [r for r in self.releases if r["tagName"] != "v1.0.0-1"]
        self.assertEqual(versions(self.look_up(c)[0]), ["2.0.0-1", "1.2.0-1"])

    def test_counts_alone_change_the_list_once_a_day(self):
        first, *_ = self.look_up()
        self.info["stargazerCount"] = 8
        self.now += datetime.timedelta(hours=6)
        self.assertEqual(self.look_up(first), (first, [], {}))
        self.now += datetime.timedelta(hours=18)
        later, *_ = self.look_up(first)
        self.assertEqual((later["apps"][0]["stars"], self.loaded), (8, 1), "and the package is not downloaded again")

    def test_a_release_that_does_not_fit_leaves_the_one_before(self):
        before, *_ = self.look_up()
        for what, change in {
            "not higher": lambda: self.release("1.0.0-1"),
            "0.9.0-1": lambda: self.release("0.9.0-1"),
            "must be called": lambda: self.release("1.1.0-1", name="app.ipk"),
            "postinst is missing": lambda: self.release("1.1.0-1", control_postinst=None),
            "more than one": lambda: self.releases[0]["releaseAssets"]["nodes"].append({"name": "b.ipk", "downloadCount": 0}),
            "open source license": lambda: self.info.update(licenseInfo=None),
            "does not answer": lambda: setattr(self, "down", True),
        }.items():
            change()
            found, notes, _ = self.look_up(before)
            self.assertEqual(found, before, what)
            self.assertIn(what, notes[0])
            self.assertIn("the release before stays", notes[0])
        self.assertEqual(self.look_up()[0]["apps"], [], "and there is none before: left out")

    def test_an_app_that_is_gone(self):
        before, *_ = self.look_up()
        good, releases = self.info, self.releases
        for info in (None, {**good, "isArchived": True}, {**good, "isPrivate": True}):
            self.info = info
            self.assertEqual(self.look_up(before)[0]["apps"], [])
        self.info = good
        for self.releases in ([], [{**releases[0], "releaseAssets": {"nodes": []}}]):
            found, notes, _ = self.look_up(before)
            self.assertEqual((found["apps"], notes), ([], ["my-app: the latest release has no .ipk file; left out"]))

    def test_a_thousand_apps(self):
        entries = [{"name": f"app-{i}", "repository": f"https://github.com/someone/app-{i}", "category": "tools"} for i in range(1000)]
        asked = []

        def api(question):
            asked.append(question)
            names = re.findall(r'(a\d+): repository\(owner: "someone", name: "(app-\d+)"\)', question)
            if len(asked) == 2:
                return {"errors": [{"message": "Something went wrong"}]}
            return {"data": {a: {**self.info, "latestRelease": self.releases[0], "releases": {"nodes": self.releases}} for a, _ in names}}

        out = apps.newest(entries, api)
        self.assertEqual((len(asked), len(out)), (20, 1000))
        self.assertTrue(out["app-999"]["url"].startswith("https://github.com/someone/app-999/releases/download/"))
        failed = [n for n, r in out.items() if isinstance(r, apps.Stop)]
        self.assertEqual((len(failed), failed[0]), (50, "app-50"), "one question without an answer touches only its own apps")

    def test_a_withdrawn_app(self):
        before, *_ = self.look_up()
        catalog, notes, icons = self.look_up(before, {"my-app": {"reason": "It sends passwords away", "harmful": True}})
        self.assertEqual((catalog["apps"], notes), ([], ["my-app: withdrawn; left out"]))
        with tempfile.TemporaryDirectory() as out:
            apps.write_site(catalog, icons, out)
            with open(os.path.join(out, "apps", "my-app.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"format": 1, "withdrawn": {"name": "my-app", "reason": "It sends passwords away", "harmful": True}})
        self.assertIsInstance(apps.read_withdrawn(), dict)

    def test_the_site(self):
        catalog, _, icons = self.look_up()
        name = catalog["apps"][0]["icon"]
        self.assertRegex(name, r"^icons/my-app-[0-9a-f]{12}\.svg$")
        with tempfile.TemporaryDirectory() as out:
            def read(path):
                with open(os.path.join(out, path), "rb") as f:
                    return f.read()
            apps.write_site(catalog, icons, out)
            short = json.loads(read("catalog.json"))
            self.assertNotIn("descriptions", short["apps"][0], "other languages are read only by those who need them")
            self.assertEqual(json.loads(read("i18n/de.json")), {"format": 1, "descriptions": {"my-app": catalog["apps"][0]["descriptions"]["de"]}})
            live = apps.read_site("https://live", lambda url, missing=False: read(url.removeprefix("https://live/")))
            self.assertEqual(live, json.loads(json.dumps(catalog)), "read again it is the same, so nothing is published without a change")
            self.assertEqual(json.loads(read("apps/my-app.json")), {"format": 1, "app": catalog["apps"][0]})
            self.assertEqual(read(name), example().files["app/icon.svg"])
        # nothing new about this app, but the site is written: its icon comes from the live site
        with tempfile.TemporaryDirectory() as out:
            asked = []
            apps.write_site(catalog, {}, out, "https://live", lambda url: asked.append(url) or b"old")
            self.assertEqual((asked, os.listdir(os.path.join(out, "icons"))), ([f"https://live/{name}"], [name[6:]]))


if __name__ == "__main__":
    unittest.main()
