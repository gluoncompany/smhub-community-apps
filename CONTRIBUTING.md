# Offer an app

## What an app looks like

Your repository on GitHub is public, has an open source license, and contains:

| Path | What it is |
|---|---|
| `app/` | Your files. They land in `/opt/<name>/` on the hub. |
| `control/control` | Name, version, description, the oldest OS version it runs on |
| `control/schema.json` | What the hub has to know: the port of your page, your data folder, your settings |
| `control/openrc` | The service that runs your app |
| `control/postinst`, `prerm`, `postrm` | Small scripts for installing and removing |
| `translations/` | Optional. One file for each other language, for example `de.json` |
| `CHANGELOG.md` | Optional. The hub shows it on your app's page. |
| `LICENSE` | Your license |

[example/](example) has all of these files. Copy it, change `my-app` to your app's name everywhere, choose a free port, and put your own files into `app/`. [AGENTS.md](AGENTS.md) explains every file and every setting, step by step. If you work with an AI agent, let it read that file.

Good to know:

- The hub has one 1 GHz RISC-V core and about 490 MB of memory for everything. Python 3 is there, with its standard library. For Node.js add `Depends: nodejs`.
- `Version` is `1.2.3-1`: your version, and after the dash the number of the package.
- **Icon:** put a square SVG or PNG file, at most 32 kB, into `app/` and name it in `control/schema.json`: `"icons": { "icon": "icon.svg" }`. The Community tab shows it. Without one the hub shows the first letter of the app's name.
- **Other languages:** add one file for each, for example `translations/de.json`, with the description, the settings and the names of their options. [AGENTS.md](AGENTS.md) shows how. The hub uses the user's language, and English where a translation is missing.
- **Only for some hubs?** Say in `control/schema.json` what the app needs, for example `"requires": { "features": ["ambient_light"] }` for the light ring. Hubs without it say why they cannot install the app. [AGENTS.md](AGENTS.md) lists everything you can ask for.
- Ports: 1024 to 19999, and not one that the hub or another app uses. The program tells you.

## Package your app

You need Python 3, and this repository on your computer:

```bash
git clone https://github.com/smlight-smhub/smhub-community-apps
python3 smhub-community-apps/tools/apps.py package my-app --out out
```

`my-app` is your folder. The program looks at the form of your app, says what to correct, and makes one file, for example `out/my-app_1.0.0-1_all.ipk`. Keep the file's name.

**Python and Node.js** apps are only packed. For Node.js, run `npm ci --omit=dev` in `app/` first, because the hub does not run `npm install`, and turn TypeScript into JavaScript. **A program in Go, Rust or C** has to be compiled before, for `linux/riscv64` and linked statically. Put it into `app/`, set `Architecture: riscv64`, and say in your README how you built it.

## Try it

Copy the file to your hub and install it:

```bash
scp out/my-app_1.0.0-1_all.ipk smlight@<address of the hub>:/tmp/
ssh -t smlight@<address of the hub> sudo opkg install /tmp/my-app_1.0.0-1_all.ipk
```

Your app is now under **Apps**. Start it, open it, change a setting, restart the hub, remove the app. Nobody does this for you later.

## Release it

**By itself:** the example has `.github/workflows/release.yml`. With it, every push with a new `Version` is packaged and released on GitHub, and you need nothing on your computer.

**By hand:** make a release in your own repository, with a tag like `v1.0.0-1`, and attach the `.ipk` file to it. On GitHub's page: **Releases > Draft a new release**, drag the file into the box, **Publish release**. Or:

```bash
gh release create v1.0.0-1 out/my-app_1.0.0-1_all.ipk --title "1.0.0-1" --notes "First release"
```

The hubs download this file from your repository, and GitHub counts the downloads.

## Add it to the list

1. Fork this repository and add `apps/my-app.json`:

   ```json
   {
     "name": "my-app",
     "repository": "https://github.com/you/my-app",
     "category": "tools"
   }
   ```

   The category is one of `radio` (Zigbee, Thread, Z-Wave), `automation`, `energy`, `climate`, `lighting`, `security`, `monitoring`, `notifications`, `dashboards`, `bridges`, `network`, `media`, `hardware`, `backup`, `tools`. Write it in English: the hub shows its name in the user's language. [AGENTS.md](AGENTS.md#8-add-it-to-the-list) says what belongs where.

2. Open a pull request. A program looks at the form of your app, and its summary says what to correct.
3. After the merge the hubs show the app.

## Publish an update

Raise `Version` in `control/control` and push. With the workflow that is all; without it, package the app again and make a new release with the new file. Nothing has to be changed here. Within about six hours hubs that have your app offer the update.

The hubs get the latest release, never a pre-release. If the form of the new file is not right, they stay with the release before.

## Rules

1. **Everything can be read.** No packed or hidden code. The app downloads no further code, and does not update itself.
2. **It stays in its place.** Its files are in `/opt/<name>/`. It changes nothing of other apps or of the hub without the user asking for it, and a removal takes its service and scripts with it.
3. **No open doors.** A page that changes settings of the hub or the network, or shows passwords or keys, needs a sign-in. Everybody on the network can reach your port.
4. **As few rights as possible.** It runs as the user `smlight`, unless it cannot work that way. The README says why, and the hub shows "Runs as root" on the app's card.
5. **Nothing leaves the hub unasked.** No tracking and no statistics. If the app talks to a service on the internet, its README says which and what for.
6. **Honest.** The name and the page do not look like an official SMLIGHT app, and the README says what the app does.
7. **Looked after.** You answer issues. An app whose repository or package is gone leaves the list by itself.

You are responsible for your app and for keeping to these rules. SMLIGHT does not check that, and can refuse an app or take it off the list at any time. An app that does harm is withdrawn: hubs that have it stop it and tell their users why.
