# Bootables

Browse the catalog at **https://bootables.org/**.

A public catalog of bootc images, signed by the people who build them.

Anyone who builds a bootc image can list it here with a small YAML file and a few
screenshots, so people can find it, see what it looks like and switch to it. A
GitHub Actions bot checks every listing: the image exists and is public, it is a
bootc image, and it carries a valid cosign signature from the workflow or key the
listing names.

The catalog is published as a website on GitHub Pages and as a signed
`catalog.json` that any tool can read. Images stay on their own registries; the
catalog only stores listings, so it costs nothing to run.

## Layout

| Path | What it is |
| --- | --- |
| `images/<owner>/<id>/image.yml` | One listing. `<owner>` is the GitHub owner of the source repository. |
| `images/<owner>/<id>/screenshots/` | Up to 5 screenshots, 500 KB each, or links to the project's own screenshots. |
| `images/<owner>/<id>/README.md` | Optional longer description. |
| `families.yml` | Groups owners into families for the home page, such as Universal Blue or TunaOS. |
| `schema/image.schema.json` | The listing format. |
| `scripts/bootables.py` | Validates listings, checks images, builds the site. |
| `site/` | The website: plain HTML, CSS and JavaScript, no build step. |
| `.github/workflows/` | PR checks, auto-merge for maintainer updates, issue submissions, nightly publish. |

## Published files

- `https://bootables.org/` - the website
- `https://bootables.org/v1/catalog.json` - every listing with its latest check
- `https://bootables.org/v1/catalog.json.sigstore.json` - cosign bundle for catalog.json, signed by `publish.yml` on `main`

Verify the catalog with:

```sh
cosign verify-blob \
  --bundle catalog.json.sigstore.json \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/tuna-os/bootables/.github/workflows/publish.yml@refs/heads/main \
  catalog.json
```

## Using the catalog in a tool

`catalog.json` lists every entry with its image reference, how it is signed, and
the result of the latest check (digest, signer, architectures, build date). Each entry names its family, and a top-level `families` list gives them in display order. Read
it, verify the bundle above, and check each image's signature yourself before you
use it.

[Escape Hatch](https://github.com/tuna-os/escape-hatch) is one such tool. Each entry
has an `escapeHatch` block; when `available` is true, Escape Hatch can build an
installer with:

```sh
tunaos-media-helper build --image "<escapeHatch.imageRef>" --signed-by "<escapeHatch.signedBy>"
```

`imageRef` is pinned to the digest the catalog checked. The helper checks the
signature again before it builds. Today the helper accepts only keyless
signatures made by a workflow in the source repository on `main`, so listings
signed with a key pair, or by a reusable workflow in another repository, are full
listings in the catalog but are not offered in Escape Hatch yet.

`escapeHatch.signer` names the signer the way the next helper does
([escape-hatch#236](https://github.com/tuna-os/escape-hatch/issues/236)): a keyless
signer as `OWNER/REPO` or `OWNER/REPO@BRANCH`, or a cosign key as
`OWNER/REPO@BRANCH:PATH` with its `keySha256`, taken from the key file when the
listing last passed its check. `signer.args` holds the helper flags, so with that
helper every listing on ghcr.io or quay.io that passed its check can be built with:

```sh
tunaos-media-helper build --image "<escapeHatch.imageRef>" <escapeHatch.signer.args...>
```

## Run it locally

```sh
pip install -r scripts/requirements.txt
python3 scripts/bootables.py validate
python3 scripts/bootables.py check images/tuna-os/ohio   # needs skopeo and cosign
python3 scripts/bootables.py build --out _site && python3 -m http.server -d _site
```

## Listing your image

See [CONTRIBUTING.md](CONTRIBUTING.md).
