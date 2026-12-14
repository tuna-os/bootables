# Listing an image

Anyone who builds a bootc image can list it. The process follows
[Artifact Hub](https://artifacthub.io) and [Flathub](https://flathub.org):
listings live in Git, a bot checks them, and a person reviews each new listing once.
After that, its own maintainers update it without waiting for anyone.

## What an image needs

- Public on a container registry (GitHub Container Registry is the usual one).
- The `containers.bootc=1` label, which bootc base images already set.
- A cosign signature, either:
  - **keyless**, from a GitHub Actions workflow in your repository
    (`cosign sign --yes "$IMAGE@$DIGEST"` with `id-token: write`), or
  - **a key pair**, with `cosign.pub` committed to your repository.
    If you sign without uploading to the public transparency log, add `transparencyLog: false` under `signature`.
- Any architecture bootc supports. Tools that make installers (Escape Hatch among
  them) may need amd64.

## Two ways to submit

**Pull request.** Fork this repository and add `images/<owner>/<id>/image.yml`,
where `<owner>` is the GitHub owner of your source repository:

```yaml
id: my-image-gnome
name: My Image
variant: GNOME                # optional
summary: One sentence about who it is for.
image: ghcr.io/owner/my-image
tag: stable
source: owner/my-image
signature:
  keyless:
    issuer: https://token.actions.githubusercontent.com
    identityRegexp: ^https://github\.com/owner/my-image/\.github/workflows/build\.yml@refs/heads/main$
  # or, for a key pair:
  # key: https://raw.githubusercontent.com/owner/my-image/main/cosign.pub
desktop: gnome
base: Fedora 44
backend: ostree               # or composefs
architectures: [amd64]
hardware: [nvidia]            # optional: nvidia, handheld, apple, arm, server
homepage: https://example.org
maintainers: [your-github-handle]
screenshots:
  - file: screenshots/desktop.png
    caption: The desktop after first boot
```

The full format is in [schema/image.schema.json](schema/image.schema.json).

Visitors can filter the catalog by desktop, base image and hardware. Leave
`hardware` out and the catalog works it out from your variant, keywords,
desktop and architectures (NVIDIA in the variant, `handheld` or a Game Mode
desktop, `mac` or `t2` keywords, arm64 builds, or no desktop for servers). Set
it when that guess is wrong; `hardware: []` means general PCs only.
Add up to 5 screenshots (PNG, JPEG or WebP, 500 KB each) in `screenshots/`, and
an optional `README.md` with a longer description.

If your project already publishes screenshots, you can link them instead of
copying them, with a credit line that the site shows under them:

```yaml
screenshots:
  - url: https://raw.githubusercontent.com/you/your-image/main/docs/desktop.png
    caption: The desktop after first boot
    credit: Screenshot from the project README
```

The site downloads linked screenshots each night and shrinks them to WebP. If a
link stops working, it keeps the last copy it had.

Every image with a desktop is also booted in a virtual machine once a week. The
VM signs in to a demo account (user `demo`, password `bootables`, handed in
through systemd credentials, so the installed image is not changed) and the
site shows the first screen, the signed-in desktop and what the Super key opens,
after any screenshots you give. A variant with no screenshots at all shows
those of a sibling with the same name and desktop.

**Issue form.** Open a [Submit an image](../../issues/new?template=submit-image.yml)
issue. The bot turns it into a pull request; push screenshots to that branch.

## What the bot checks

On every pull request, `PR checks` runs for each changed listing:

1. The YAML matches the schema, the folder matches `owner/id`, and the id is unique.
2. The signing identity or key belongs to the source repository's owner.
3. The image and tag exist and are public.
4. The image has `containers.bootc=1`, and the listed architectures are in it.
5. `cosign verify` passes for the exact digest with the listed identity or key.
   When it fails, the job says who actually signed the image, so you can fix the listing.
6. Screenshots exist, are listed, and are small enough.

## Review

- **New listing:** a catalog maintainer checks that the submitter can speak for
  the source repository (a member of its org, or its owner), that the name and
  screenshots aren't misleading, and that the image is what it says. Then they merge.
- **Update by a listed maintainer:** merges by itself once the checks pass.
- **Anything else** (changes to the schema, scripts or site): a catalog maintainer reviews it.

## After it's listed

The catalog checks every listing each night. A listing whose image goes missing
or loses its signature is marked "Failing checks" right away and hidden after 30
days. An image not rebuilt in 120 days gets a "Not updated in 120 days" badge.

## Listings made by the catalog team

Some popular images were listed by the catalog team so the catalog isn't empty.
Their `maintainers` list is empty. If you maintain one, open a pull request that
adds yourself to `maintainers` (and screenshots, if you like), and a catalog
maintainer will merge it after checking you can push to the source repository.

## Removal

Open a [Report an image](../../issues/new?template=report-image.yml) issue.
Owners can remove their own listing with a pull request at any time. The catalog
team removes listings that are malicious, misleading or abandoned.
