# Community apps for the SMLIGHT SMHUB

Apps for the [SMHUB](https://smlight.tech) made by its users. This repository is the list of them.

## Use an app

On the hub's web page open **Apps**, then the **Community** tab. If it stays empty, update the hub first.

**Know what you install.** These apps are made by other people. SMLIGHT does not make, check or support them. An app can do anything on your hub, so install only what you trust. Its source is linked on its page in the hub.

- **An app does not work:** open an issue in the app's own repository. The link is on its page in the hub.
- **An app does harm:** [report it privately](../../security/advisories/new), so that it can be taken off the list.

## Offer your app

Your app stays in your own repository, and the hubs download it from your releases.

- [CONTRIBUTING.md](CONTRIBUTING.md): how to package, try, release and list an app, and the rules
- [AGENTS.md](AGENTS.md): the same in full detail, for AI agents, from an empty folder to the app on every hub
- [example/](example): a complete small app to start from

## How it works

1. Each file in [apps/](apps) is one app: its name, the address of its repository, and its category.
2. A pull request adds such a file. A program looks at the form of the app's package: its files, version and port. Nobody judges what the app does.
3. Every six hours the latest release of every app is looked up, with its stars, forks and downloads once a day. If something changed, the [list](https://smlight-smhub.github.io/smhub-community-apps/v1/catalog.json) that the hubs read is published again.
4. A hub reads the list when somebody opens the Community tab, and downloads an app from its author's release when somebody installs it. For updates it asks only about the apps it has.

An app that is taken off the list disappears from the Community tab, and hubs that have it keep it. An app that does harm is withdrawn in [withdrawn.json](withdrawn.json): hubs that have it stop it and tell their users why.

The list and its tool are under the [MIT License](LICENSE). Each app has its own license.
