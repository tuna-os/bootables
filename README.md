# Bootables

A catalog of bootc images, signed by the people who build them.

People list their images here with a small YAML file and a few screenshots. A
GitHub Actions bot checks every listing: the image exists and is public, it is a
bootc image, and it carries a valid cosign signature from the workflow or key
the listing names. The catalog is published as a static site on GitHub Pages and
as a signed `catalog.json` that [Escape Hatch](https://github.com/tuna-os/escape-hatch)
reads to offer community images.

Images stay on their own registries. The catalog only stores listings, so it costs
nothing to run.

## Layout

| Path | What it is |
| --- | --- |
| `images/<owner>/<id>/image.yml` | One listing. `<owner>` is the GitHub owner of the source repository. |
| `images/<owner>/<id>/screenshots/` | Up to 5 screenshots, 500 KB each. |
| `images/<owner>/<id>/README.md` | Optional longer description. |
| `schema/image.schema.json` | The listing format. |
| `scripts/bootables.py` | Validates listings, checks images, builds the site. |
| `site/` | The website: plain HTML, CSS and JavaScript, no build step. |
| `.github/workflows/` | PR checks, auto-merge for maintainer updates, issue submissions, nightly publish. |

## Published files

- `https://tuna-os.github.io/bootables/` - the website
- `https://tuna-os.github.io/bootables/v1/catalog.json` - every listing with its latest check
- `https://tuna-os.github.io/bootables/v1/catalog.json.sigstore.json` - cosign bundle for catalog.json, signed by `publish.yml` on `main`

Verify the catalog with:

```sh
cosign verify-blob \
  --bundle catalog.json.sigstore.json \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity https://github.com/tuna-os/bootables/.github/workflows/publish.yml@refs/heads/main \
  catalog.json
```

## For Escape Hatch

Each entry has an `escapeHatch` block. When `available` is true, Escape Hatch can
build an installer with:

```sh
tunaos-media-helper build --image "<escapeHatch.imageRef>" --signed-by "<escapeHatch.signedBy>"
```

`imageRef` is pinned to the digest the catalog checked. The helper checks the
signature again before it builds. Today the helper accepts only keyless
signatures made by a workflow in the source repository on `main`, so listings
signed with a key pair, or by a reusable workflow in another repository, show on
the site but are not offered in Escape Hatch yet.

## Run it locally

```sh
pip install -r scripts/requirements.txt
python3 scripts/bootables.py validate
python3 scripts/bootables.py check images/tuna-os/ohio   # needs skopeo and cosign
python3 scripts/bootables.py build --out _site && python3 -m http.server -d _site
```

## Listing your image

See [CONTRIBUTING.md](CONTRIBUTING.md).
