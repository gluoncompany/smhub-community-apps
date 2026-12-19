# Build and release an app for the SMLIGHT SMHUB

This is the complete path from an empty folder to an app that every hub shows in **Apps > Community**. It is written for AI agents and holds for people too. Follow the steps in order. Each has its commands, what you must see, and what to do when you do not.

**What you need from your user before you start**

1. What the app should do.
2. A GitHub account you may publish with. Check with `gh auth status`.
3. A hub you may test on: its address and the password of the user `smlight`. Without one, stop after step 5 and say that the app is not tested.

**Ask your user before** you make a repository or a release public (step 7), and before you open the pull request (step 8).

**On your computer:** `git`, Python 3.10 or newer, the GitHub CLI `gh`, and a POSIX shell (on Windows: Git Bash).

## 1. What you are building

An app is a folder with two parts. `tools/apps.py` in this repository packs it into one `.ipk` file. You attach that file to a release of your own repository. This repository only lists your app's address.

```
my-app/
  app/                 your files; they are in /opt/my-app/ on the hub
  control/
    control            name, version, description
    schema.json        what the hub shows: page, icon, settings, data folder
    openrc             the service that runs your app
    postinst           runs after an install and after an update
    prerm              runs before a removal and before an update
    postrm             runs after a removal
  translations/        optional: de.json, fr.json, ...: the same texts in other languages
  CHANGELOG.md         optional, shown on the app's page in the hub
  LICENSE              an open source license
  README.md            what the app does
  .github/workflows/release.yml   packages and releases the app after a push
```

**The hub:** one 1 GHz RISC-V core (`riscv64`), about 490 MB of memory for everything, Linux with OpenRC and BusyBox. No Docker, no compiler, no systemd.

| Written in | What to do |
|---|---|
| Python | Python 3 is on the hub, with the standard library only. Put other pure Python packages into `app/` (`pip install --target app/lib --no-deps <package>`) and add that folder to `sys.path`. No packages with compiled parts. |
| Node.js (JavaScript, TypeScript) | Add `Depends: nodejs` to `control/control`: the hub installs Node.js 22 or newer with the app. In `control/openrc` set `command="/opt/bin/node"` and `command_args="/opt/my-app/server.js"`. Run `npm ci --omit=dev` in `app/` before you package it, so that `node_modules` is in there: the hub does not run `npm install`. No packages with compiled parts (`.node` files). Turn TypeScript into JavaScript first, and leave the sources out of `app/`. A bundler such as esbuild makes the app much smaller. The example app takes about 45 MB of memory in Node.js and 18 MB in Python. |
| Go, Rust, C | Build it on your computer for `linux/riscv64`, linked statically, and put the program into `app/`. Set `Architecture: riscv64`. Say in the README how it was built. Go: `CGO_ENABLED=0 GOOS=linux GOARCH=riscv64 go build`. |

**Limits:** 20 MB for the whole app, 10 MB for one file, 2,000 files. No links, plain file names.

## 2. Start from the example

Choose a name: lower case letters, digits and single dashes, at most 40 characters, not starting with `smhub` or `smlight`. `NAME` and `ACCOUNT` are used in all later steps.

```bash
NAME=my-app
ACCOUNT=$(gh api user --jq .login)
git clone https://github.com/smlight-smhub/smhub-community-apps
cp -r smhub-community-apps/example "$NAME"
grep -rl -e my-app -e 'github.com/you' "$NAME" | xargs sed -i.bak -e "s#github.com/you/#github.com/$ACCOUNT/#g" -e "s/^Maintainer: you$/Maintainer: $ACCOUNT/" -e "s/my-app/$NAME/g"
find "$NAME" -name '*.bak' -delete
cp smhub-community-apps/LICENSE "$NAME/LICENSE"
```

In `$NAME/LICENSE` put your user's name into the copyright line. Any license that GitHub recognizes as open source is fine.

Then change the example's texts: `My app` in `app/`, in `control/openrc` and in `control/schema.json`, and the README.

**You must see:** `grep -rni 'my-app\|my app\|/you/' "$NAME"` prints nothing, unless your app is called my-app.

## 3. Describe the app

### `control/control`

One line for each field. No other fields are allowed.

| Field | Value |
|---|---|
| `Package` | The app's name |
| `Version` | `1.2.3-1`: your version, a dash, the number of the package. Each release needs a higher one. |
| `Architecture` | `all`, or `riscv64` when a compiled program is in it |
| `Maintainer` | Your account's name |
| `Homepage` | `https://github.com/ACCOUNT/REPOSITORY`, exactly as in the list later |
| `Description` | One sentence, at most 200 characters. People see it in the Community tab. |
| `Required-OS-Version` | The oldest SMHUB OS it runs on: `1.0.0` |
| `Depends` | Optional: other packages the app cannot work without, with commas between them: `nodejs`, or another app of this list. The hub installs them first. Python 3 and the MQTT broker Mosquitto are always there and need no entry. |

### `control/schema.json`

The hub builds the app's page from this file. `system` is needed, `config` is optional. The packaging tool adds `"schema": 1`, the number of this format.

```json
{
  "system": {
    "iframe_port": { "default": 8190, "type": "integer" },
    "service": { "default": true, "type": "boolean" },
    "data_dir": { "default": "/opt/my-app/data", "type": "path" },
    "icons": { "icon": "icon.svg" },
    "config_sources": [{ "name": "my-app", "provider": "json", "path": "/opt/my-app/data/config.json" }]
  },
  "config": {
    "title": { "type": "string", "default": "My app works", "maxLength": 60, "path": "title", "label": "Title" }
  }
}
```

| In `system` | What the hub does with it |
|---|---|
| `iframe_port` | Shows your web page from this port inside the hub, adds it to the menu, and makes it reachable over https. Leave it out if the app has no page. 1024 to 19999, and not one that another app uses; step 5 tells you. |
| `service` | Shows Start, Stop, Restart and "Start with the hub". The service has the app's name. |
| `data_dir` | Your data, a folder or a list of folders inside `/opt/<name>/`. Backups contain it. |
| `icons.icon` | An SVG or PNG file in `app/`, square, at most 32 kB. Shown in the Community tab, on the app's page and in the menu. An SVG is a plain drawing: no scripts, no links. Without an icon the hub shows the first letter of the name. |
| `config_sources` | The files your settings are in: `name`, `provider` (`json`, `yaml`, `flat` for `key value` lines, `single` for one value) and `path` inside `/opt/<name>/` |
| `watchdog` | `{ "default": true, "type": "boolean" }` shows a switch. When it is on, the file `/opt/share/services/<name>.watchdog` exists, and your `openrc` may act on it. |
| `config_reset` | `{ "default": true, "type": "boolean" }` shows "Reset": it deletes `data_dir` and runs `postinst` again |

**`requires`: which hubs the app is for.** Optional, beside `system`. A hub that does not fit still shows the app, but says what is missing and does not install it. Name only what the app cannot work without.

```json
"requires": { "features": ["ambient_light"], "board": { "oldest": "0.97", "newest": "1.01" } }
```

| In `requires` | Meaning |
|---|---|
| `features` | All of these must be there. Use this, not `models`: later hubs then work without a change. |
| `not_models` | Every hub except these, for example `["nano"]`: `essential`, `premium`, `nano`, `nanomr` (every Nano MR) |
| `models` | Only these, with the same names. Only when neither a feature nor `not_models` says it: later models are then left out. |
| `board` | Board revisions, for example `{ "oldest": "0.97", "newest": "1.01" }` |
| `hub` | Versions of the hub's own software (`smhub-services` and `smhub-ui`), for example `{ "oldest": "2.3.0" }` |
| `os` | Only `{ "newest": "1.9" }`. The oldest OS is in `control/control`. |

Both ends count: `"newest": "1.01"` includes 1.01, and `"newest": "2.4"` includes 2.4.7. Leave `newest` out unless you know that something newer does not work: without it the app also runs on hubs that do not exist yet.

**This belongs to each release, not to the app.** A new release may ask for other hubs than the one before. The list keeps older releases that serve other hubs, and every hub gets the newest release that fits it. So do not delete old releases on GitHub.

Features: `ambient_light` (light ring), `audio` (3.5 mm socket), `bluetooth`, `buzzer`, `ir` (infrared), `lte` (4G module), `poe`, `sd_slot`, `silabs_radio` and `ti_radio` (who made the chip of a radio slot), `wifi`, `zwave` (Z-Wave module).

"Show in the menu" and "Start with the hub" are the user's switches. An app cannot set them.

Each entry of `config` is one field of the settings form, in this order. When the user saves, the hub writes the values into the file of `config_sources`, and the app has to read them: at each start at least, because the hub offers a restart.

| In a setting | Meaning |
|---|---|
| `type` | `string`, `integer`, `number`, `boolean`, `enum`, `password`, `list`, `separator` (a heading) |
| `path` | Where it is in the file, with dots for levels: `mqtt.server`. Needed for every setting. |
| `default` | The value before the user changes it. The file does not have it until the first save, so the app needs the same default. |
| `label`, `data_description` | Its name and a short help text, in English. Other languages: `translations/` below |
| `options` | For `enum`: the values to choose from, as `"fast"` or with a name as `{ "value": "fast", "label": "Fast" }` |
| `min`, `max`, `maxLength`, `pattern`, `pattern_message` | What is allowed |
| `required`, `read-only`, `advanced`, `placeholder` | As their names say; `advanced` hides it in the simple view |
| `source` | The `name` of its file, if it is not the app's own name |

### `translations/de.json`, one file for each language

Optional. Everything in `control/` is English. For another language add a file with its code, for example `translations/de.json`:

```json
{
  "description": "Ein Beispiel: eine Seite, die zählt, wie oft sie geöffnet wurde",
  "config": {
    "title": { "label": "Titel", "data_description": "Die Überschrift auf der Seite der App" },
    "mode": { "label": "Modus", "options": { "fast": "Schnell", "slow": "Langsam" } }
  }
}
```

`description` is the sentence of `control/control`. Under `config` each setting can have `label`, `data_description`, `placeholder`, `pattern_message` and `options`: on the left the value as in the setting, on the right its name. Only the name changes, never what is saved.

The hub shows the user's language, and English wherever a translation is missing. It has `bg` `cs` `da` `de` `el` `es` `et` `fi` `fr` `he` `hr` `hu` `it` `ja` `ko` `lt` `lv` `nb` `nl` `pl` `pt` `ro` `sk` `sl` `sr-latn` `sv` `th` `uk` `zh`. Translate only into languages you can check. The app's own page is yours to translate: the browser's language is in `navigator.language`.

### `control/openrc`, `postinst`, `prerm`, `postrm`

The example's files are complete. Change only:

- in `openrc`: `command`, `command_args` and the variables your app needs,
- `command_user="smlight:smlight"`: keep it. Remove it only if the app cannot work without root, and say why in the README. The hub shows everybody **Runs as root** on the app's card, on its page and in the question before the install.

The scripts need Unix line ends (LF) and a first line `#!/bin/sh`; `openrc` has `#!/sbin/openrc-run`. They must not ask questions or wait for a network.

## 4. Write the app

Rules that are easy to miss:

- **The page** is shown inside the hub's page, over http and https, on different ports. Use addresses without a leading slash and without a host: `fetch('api/status')`. Load nothing from the internet, no fonts and no scripts.
- **Listen** on `0.0.0.0` and the port from `schema.json`.
- **Sign-in:** everybody on the network can open the port. If the page changes settings of the hub or the network, or shows passwords or keys, it needs its own sign-in.
- **Data** goes only into `data_dir`. Files in `/opt/<name>/` beside it are replaced by an update. Write rarely: the storage wears out.
- **Logs:** `openrc` sends the output to `/var/log/<name>.log`, which is in memory. Do not write a line for every request.
- **No code from elsewhere:** the app does not download code and does not update itself.
- **Other apps:** stop or change them only when the user asks for it, and put them back.

All rules are in [CONTRIBUTING.md](CONTRIBUTING.md#rules).

## 5. Make the package

```bash
python3 smhub-community-apps/tools/apps.py package "$NAME" --out out
```

**You must see** `✅ The form is right` and at the end `Made: out/<name>_<version>_<architecture>.ipk`. Do not rename the file.

Each `❌` line says what is wrong and where. Correct it and run the command again. Common ones:

| Message | Do this |
|---|---|
| `port ... is used by the hub` | Choose another port, in `schema.json` and in `openrc` |
| `Windows line ends` | `sed -i 's/\r$//' "$NAME"/control/*` |
| `Homepage must be ...` | The full address of your repository in `control/control` |
| `is in no channel of the hub` | `Depends` can name only packages of the hub, for example `nodejs` |

`Worth a look` lines are no faults. Read each one, and be able to say why your app does this.

## 6. Test it on a hub

```bash
HUB=<address of the hub>
FILE=$(ls out/${NAME}_*.ipk)
scp "$FILE" smlight@$HUB:/tmp/
ssh -t smlight@$HUB "sudo opkg install /tmp/$(basename "$FILE")"
```

**You must see** `Configuring <name>.` and no error. Then go through this list. Every line must be true:

| Check | Command, or where to look |
|---|---|
| It starts | `ssh -t smlight@$HUB "sudo rc-service $NAME start; sleep 3; sudo rc-service $NAME status"` says `started` |
| Its page answers | `curl -s -o /dev/null -w '%{http_code}\n' http://$HUB:<port>/` prints `200` |
| It writes no errors | `ssh smlight@$HUB "cat /var/log/$NAME.log"` |
| It is modest | `ssh smlight@$HUB "top -b -n 1 \| grep -i $NAME"`: idle, it needs about 0 % of the processor |
| It is in the hub | `http://$HUB/apps/<name>`: name, icon, **Open app**, and the settings if it has any |
| Settings work | Change one, save, restart the app there, look at the app |
| It survives a restart | Restart the hub, wait two minutes, open the app again |
| It goes cleanly | **Remove** on its page. Then `ssh smlight@$HUB "ls /etc/init.d/$NAME"` says `No such file` |
| It updates | Install the old version, raise `Version`, make the package again, install that one over it: the data is still there |

Ask your user to look at the page in the hub, or take a picture of it. A `200` does not mean that the page is right.

## 7. Publish your repository and the release

Ask your user first: this makes the app public.

```bash
cd "$NAME"
git init -b main && git add -A && git commit -m "$NAME 1.0.0"
gh repo create "$NAME" --public --source . --push --description "<your description>"
sleep 5; gh run watch --exit-status "$(gh run list --workflow release.yml --limit 1 --json databaseId --jq '.[0].databaseId')"
cd ..
```

The push starts `.github/workflows/release.yml`. It packages the app again and makes the release `v<version>` with the file. If you do not want that, delete the workflow before the push and make the release yourself: `gh release create v1.0.0-1 ../out/${NAME}_1.0.0-1_*.ipk --title "1.0.0-1" --notes "First release"`.

**You must see:**

```bash
gh api "repos/$ACCOUNT/$NAME" --jq .license.spdx_id
gh release view --repo "$ACCOUNT/$NAME" --json assets --jq '.assets[].name'
```

The first prints your license, for example `MIT`, and not `NOASSERTION` or `null`: then the text in `LICENSE` is not the exact text of a license. The second prints exactly one `.ipk` file.

Hubs download that file. GitHub counts these downloads, and people can sort by them.

## 8. Add it to the list

```bash
cd smhub-community-apps
git checkout -b "add-$NAME"
cat > "apps/$NAME.json" <<EOF
{
  "name": "$NAME",
  "repository": "https://github.com/$ACCOUNT/$NAME",
  "category": "tools"
}
EOF
GH_TOKEN=$(gh auth token) python3 tools/apps.py check --base origin/main
```

`category` is one of these words. The hub shows its name in the user's language. Take the one that says best what the app is for:

| Category | For apps about |
|---|---|
| `radio` | Zigbee, Thread, Z-Wave |
| `automation` | Rules, scenes, schedules |
| `energy` | Electricity, solar, meters, batteries, car charging |
| `climate` | Heating, cooling, ventilation, air quality |
| `lighting` | Lamps and light effects |
| `security` | Alarms, locks, cameras, presence |
| `monitoring` | Sensors, weather, the state of devices and services |
| `notifications` | Messages, calls, voice, speech |
| `dashboards` | Overviews, charts, databases, logs |
| `bridges` | Connections to other systems, brands and clouds |
| `network` | Wi-Fi, VPN, DNS, proxies |
| `media` | Music, video, TV |
| `hardware` | The hub's own light ring, buzzer, infrared, buttons, pins |
| `backup` | Copies of data, files, synchronization |
| `tools` | Everything else |

**You must see** `✅ The form is right`. This looked at the published file, not at your folder.

Ask your user, then:

```bash
git add "apps/$NAME.json" && git commit -m "Add $NAME"
gh repo fork --remote --remote-name fork
git push -u fork "add-$NAME"
gh pr create --repo smlight-smhub/smhub-community-apps --head "$ACCOUNT:add-$NAME" --title "Add $NAME" --body "<what the app does, one or two sentences>"
gh pr checks --watch
```

**You must see** the check `check` pass. If it fails, its summary says why: correct it, push again. One pull request adds one app and changes no other file.

SMLIGHT merges it. Nobody tests your app for you, so do not skip step 6.

## 9. See it arrive

After the merge the list is written again within minutes. Until then this answers 404:

```bash
curl -fsSL https://smlight-smhub.github.io/smhub-community-apps/v1/apps/$NAME.json
```

**You must see** your app with its version. On a hub: **Apps > Community**. Install it from there once, as your users will.

## 10. Publish an update

Nothing changes in this repository.

1. Raise `Version` in `control/control`, and write into `CHANGELOG.md` what is new, the newest version first, under a heading with its number.
2. Steps 5 and 6, with the test of the update.
3. `git commit` and `git push` in your repository. The workflow makes the release because the version is new. Without the workflow: `gh release create v<version> ../out/<file>.ipk`. The release must be the latest one, not a pre-release.

Within about six hours hubs that have the app offer the update. If something is wrong with the new file, hubs stay with the release before, and the latest run of [Catalog](../../actions/workflows/catalog.yml) says why.

To take an app off the list, open a pull request that deletes its file in `apps/`. It also leaves the list when its repository is deleted or archived. Hubs that have it keep it.

## Report to your user

Say what you did and what you did not do: the version, the address of the release, the pull request, which checks of step 6 you ran on which hub, and which you did not.
