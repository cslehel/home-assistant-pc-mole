# Publish PC Mole in the Marketplace

This is a checklist for the maintainer. Since Home Assistant 2026.11, HACS is part of Home Assistant as **Settings → Marketplace**. To get a listing, open a pull request to [hacs/default](https://github.com/hacs/default). The Marketplace reads the same list. For the rules, see the [HACS publishing documentation](https://hacs.xyz/docs/publish/start).

## Current state

On 2026-12-14, the maintainer did steps 1 to 6:

- the repository is public, with a description, topics and issues;
- the HACS and hassfest jobs passed on the release v0.9.2;
- the pull request is [hacs/default#16397](https://github.com/hacs/default/pull/16397). All 14 automatic checks of HACS passed. It waits for the review (step 7).

## 1. Check the release

- The latest GitHub release is a **full release**, not a draft or a pre-release. Its *Tests* and *Windows build* runs passed.
- `custom_components/pcmole/manifest.json`, `pyproject.toml` and `pcmole/__init__.py` have the version of that release.
- **Keep your email address private.** On 2026-11-27, a check of the history found no secrets in any branch or tag. Each commit uses the GitHub no-reply address `70563667+cslehel@users.noreply.github.com`. In **GitHub → Settings → Emails**, keep **"Keep my email addresses private"** and **"Block command line pushes that expose my email"** on.

## 2. Make the repository public

Use **GitHub → repository → Settings → General → Danger Zone → Change visibility → Public**, or this command:

```bash
gh repo edit cslehel/home-assistant-pc-mole --visibility public --accept-visibility-change-consequences
```

> [!WARNING]
> **Before you make the repository public, check what becomes visible.** The code, the full history, the issues and the releases become visible to all persons.

The PCs continue to update. They no longer need `updates.github_token`, and you can remove it from `config.yaml`.

## 3. Set the description, the topics and the issues

The repository must have a description and topics, and the issues must be on:

```bash
gh repo edit cslehel/home-assistant-pc-mole --enable-issues \
  --description "Windows service + Home Assistant integration for PC screen-time limits and monitoring" \
  --add-topic home-assistant --add-topic hacs --add-topic integration \
  --add-topic parental-control --add-topic screen-time --add-topic windows
```

The repository name must not contain "HACS".

## 4. Run the validations

The *hacs* job of the **Tests** workflow runs only for a public repository. Run **Actions → Tests → Run workflow** on `main`. These two jobs must pass, without `ignore`, because the list accepts none:

- **hacs**: `hacs/action`, category `integration`;
- **hassfest**: the check of Home Assistant for the manifest, the translations and the brand images. The list refuses a submission with a `[BRAND_IMAGES]` warning.

Keep the links of the two jobs. The pull request asks for them.

## 5. Make a release after the validations passed

The checklist of the pull request asks for a release **after** the validations passed. Do these steps:

1. Change the version in `pcmole/__init__.py`, `manifest.json` and `pyproject.toml`.
2. Add a section for the version to `CHANGELOG.md`.
3. Push the change and the tag `vX.Y.Z`, or run **Actions → Release → Run workflow**.
4. Check that the release is a full release with the Windows zip file.

The jobs of the tag run of a release finish before the release workflow publishes the release. Thus the links of these jobs satisfy the checklist.

## 6. Open the pull request to hacs/default

Open it from your **personal** account, not from an organization. Thus the maintainers can edit the branch.

```bash
gh repo fork hacs/default --clone=false
git clone https://github.com/<you>/default.git && cd default
git remote add upstream https://github.com/hacs/default.git
git fetch upstream master && git checkout -b add-pc-mole upstream/master
git config user.email "70563667+cslehel@users.noreply.github.com"
```

Add the line `"cslehel/home-assistant-pc-mole",` to the file `integration`, at its place in the alphabetical order (case ignored). Do not sort the full file again: the diff must show only your one line. Then run:

```bash
git diff --stat            # exactly one line added
git commit -am "Adds new integration [cslehel/home-assistant-pc-mole]"
git push -u origin add-pc-mole
gh pr create --repo hacs/default --base master --head <you>:add-pc-mole \
  --title "Adds new integration [cslehel/home-assistant-pc-mole]" --body-file body.md
```

Write `body.md` from the template of the repository (`.github/PULL_REQUEST_TEMPLATE.md`). Tick each item and add the three links:

- the release: `https://github.com/cslehel/home-assistant-pc-mole/releases/tag/vX.Y.Z`;
- the HACS job (from step 4 or 5);
- the hassfest job (from step 4 or 5).

## 7. Wait for the review

> [!CAUTION]
> **Do not comment, ask for a review or open a second pull request.** These actions can get the pull request closed. The bots check the owner, the releases, the domain and the two actions.

- **The review**: a maintainer reviews the code. Frequent requests are: blocking I/O in the event loop, actions for administrators only, unsafe HTML, and binaries that the CI did not build. The Windows zip of PC Mole comes from `release.yml`, and the integration only connects to the PC over the network.
- **If the pull request becomes a draft**: correct the problem, make a new release, and mark the pull request **Ready for review** again.
- **Duration**: the HACS documentation says that "new additions still take months to be reviewed and included" ([Include default repositories](https://hacs.xyz/docs/publish/include/)). The same page links to the backlog, which shows the state of the pull request.

## 8. After the merge

- PC Mole shows in **Settings → Marketplace**.
- On your own Home Assistant, install **PC Mole** from the Marketplace over the copy in `config/custom_components/pcmole`. Then restart Home Assistant. The entities and settings stay, because the domain is the same.
- Optional: add the Marketplace badge to the README.
