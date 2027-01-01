# Website maintenance

Klicky's product site, field guide and signed APT archive share GitHub Pages at [klicky.muneer320.tech](https://klicky.muneer320.tech/). The archive also uses `https://muneer320.github.io/klicky/`.

## Source map

| Source | Purpose |
|---|---|
| [Landing template](../packaging/apt/index.html) | Mascot-led introduction, sound room, OS setup and archive links |
| [Field guide](../packaging/apt/guide.html) | On-site installation, CLI/configuration, architecture and troubleshooting |
| [Privacy policy](../packaging/apt/privacy.html) | Input handling, local data, diagnostics and hosting |
| [Changelog template](../packaging/apt/changelog.html) | Template for the generated release history page; the builder fills it from CHANGELOG.md |
| [Styles](../assets/website/site.css) | Shared responsive light/dark design and reduced-motion behavior |
| [Small enhancement script](../assets/website/site.js) | Install tabs (including links such as `#windows-scoop`), copy buttons and one-preview-at-a-time audio |
| [Website media](../assets/website) | Optimized illustrations, sound previews and locally hosted Nunito font/license |
| [Brand assets](../assets/branding) | Final mascot art, platform marks and social poster |
| [Archive builder](../scripts/build-apt-repository.py) | Signed archive, pages, media and install/remove endpoints |
| [Browser checker](../scripts/check-website.py) | Local preview, responsive checks, axe audit and screenshots |

There is no frontend framework, remote font service, account, analytics or global keyboard listener. The small script is progressive enhancement: commands remain visible and native audio/disclosures work without JavaScript. Audio never autoplays. The mascot's greeting is finite, with all animation disabled under reduced motion.

Each Share link points to its own preview. A plain click starts native sharing where available and attempts clipboard copying in the same gesture. A checkmark and a live announcement confirm a successful copy. If copying fails, **Copy link** lets you retry. Completing or dismissing the share sheet leaves the address bar unchanged. If native sharing is unavailable or fails and copying also fails, copy the preview URL from the address bar. If the browser prevents the URL update, use the Share link’s context menu instead.

Keep the archive template markers `PUBLIC_URL`, `LATEST_VERSION`, `VERSIONS` and `FINGERPRINT`. The builder escapes dynamic metadata. Preserve relative links to `klicky.sources`, both signing-key formats and `dists/stable/InRelease`; the site must work at `/` and `/klicky/`.

`copy_site_assets` publishes the curated website/branding folders, field guide, privacy policy and four install/remove scripts. The changelog page is rendered separately from its template and then joins the same asset-versioning pass. The preferred social image is `/assets/social-preview.jpg`; `/assets/social-preview.png` remains compatible with older links. Both are 1280 × 640 and under 1 MB. The builder publishes only the curated asset directories.

The shared social poster keeps the complete illustration, wordmark and tagline visible, with side padding to fit the 2:1 card format. Use the same artwork for the README and repository social preview; update the image descriptions when the composition changes.

The homepage contributor portraits use GitHub profile URLs, with lazy loading and no local image copies. Keep their profile links and accessible names paired; written credits and contribution summaries live in [CONTRIBUTORS.md](../CONTRIBUTORS.md). The portraits stay in one row. When they overflow, a slow strip moves behind soft edge fades. Hover pauses movement; keyboard focus and reduced-motion preferences use manual scrolling. Without JavaScript the row remains manually scrollable.

## Changelog page

`packaging/apt/changelog.html` is a template, not a page. `build_repository`
renders `changelog.html` from the canonical [CHANGELOG.md](../CHANGELOG.md) on
every build, so the page and the release notes share one source. The template
markers are `LATEST_VERSION`, `RELEASE_COUNT`, `TOC`, `RELEASES`, `UNRELEASED`
and `EARLIER`, replaced in a single pass so a marker written inside release notes
stays literal text.

- Only `## <version>` and `## <version> - <date>` headings are releases; the date
  is optional and a release without one says "Date not recorded". `## Unreleased`
  renders in its own development section, and any other heading, an impossible
  date or a repeated version is skipped instead of published.
- Released history is the published stable package list, newest first. Each
  `.deb` version is matched by its upstream version, so `0.9.0-1` matches the
  `0.9.0` heading.
- A published release's notes are read from `CHANGELOG.md` at that release's
  `v<version>` tag, so editing a released section after the fact cannot change
  what the page says shipped. There is no working-copy fallback: when
  `CHANGELOG.md` at that tag cannot be read at all, because the tag is missing,
  the file is absent from it, or its text cannot be decoded, that release shows
  an explicit unavailable state and none of its working-copy text is published.
  When the file at the tag is readable but has no section for the version, the
  page reports that instead. The release link stays in both cases, because the
  package exists whether or not its notes can be read.
- A changelog section older than the first published package is kept under
  "Earlier history" and is not a stable release. A newer heading with no
  published package behind it is shown nowhere: it is neither a release nor
  history.
- Values are escaped. Only http(s), in-page and repository-relative links render;
  repository-relative links resolve on GitHub at the revision the notes were read
  from: the release tag for a published release, and the recorded commit, or
  `master` when the build recorded none, for development and earlier history. A
  malformed or unsafe destination stays plain text, a link written inside
  backticks stays code, and a code span inside a link label keeps the whole link
  clickable with a code-formatted label.
  The page needs no JavaScript: releases are native `<details>` disclosures with a
  direct anchor per version, and the newest stable release starts open.
- The builder rejects a template with a marker it cannot substitute, or with one
  of the six markers missing, so an unresolved marker cannot reach the page. A
  marker written inside release notes stays literal text, because substitution is
  a single pass over the template.
- Links stay relative, so the page works at `/` and `/klicky/`. `SITE_PAGES` in
  the builder keeps it in the asset-versioning pass, and it is listed in
  `packaging/apt/sitemap.xml` and in both website checkers.
- The Unreleased section names the commit it was read at. `--source-commit` sets
  it; without that flag the build records `git rev-parse HEAD`, and it says the
  commit is not recorded only when git detection fails.

The APT workflow's push path list does not yet include `CHANGELOG.md`, so a push
that only edits release notes does not republish this page. That publication
change is a separate proposal with its own review; this page does not depend on
it, because the tag reading works from the history the existing checkout provides
once it fetches tags.

### Qualified Edge extension point

No Edge section is rendered and no Edge download is offered. The contract a future
section must read, verified against [the Edge builder](../scripts/edge.py), is:

- The selected build is `history[0]` of `current.json` on the `edge-index` branch
  (read at `contents/current.json?ref=edge-index`). An entry carries `revision`
  (40-character commit), `version`, `qualified_at`, `manifest` (the `EDGE.json`
  URL under the `edge-<revision>` release), `sha256` of that manifest, and
  `downloads` per platform. `watermark` names the current revision.
- `EDGE.json` repeats `channel`, `schema`, `revision`, `tree`, `version`, `tag`,
  `qualified_at`, `run`, `attempt`, `qualification_sha256`, `windows_signing`
  and an `assets` inventory keyed by platform, each entry carrying `name`,
  `sha256` and `bytes`.
- The changelog snapshot for that view is `CHANGELOG.md` at the same `revision`,
  read with `git show <revision>:CHANGELOG.md`. The stable reader uses the same
  `git show` mechanism but reads a release tag, `v<version>`; the Edge reader
  reads an exact commit, so the snapshot is bound to the manifest's revision and
  tree.
- `assets` is a build payload inventory, not a feature list. A future section may
  therefore present entries as "in this snapshot", never as enabled features,
  and must state the manifest's limits, including `windows_signing: "unsigned"`
  and that the build is a prerelease.

## Artwork

The [asset library](../assets/branding) contains the shared SVG/PNG marks, mascot illustrations, wordmarks and social poster. [Meet Klicky](CHARACTER.md) describes the character. Optimized site images live in `assets/website/mascot`; native application icons are committed under `assets/branding` and `packaging/windows`.

To regenerate PNG/ICO and macOS template icons after changing their SVG sources:

```sh
npm ci --prefix tools/branding --ignore-scripts
npm run --prefix tools/branding build
```

Desktop helpers also embed fallbacks generated by [the helper-icon exporter](../scripts/export-helper-icons.py). After the commands above, make sure ImageMagick 7's `magick` command is available, then update the Omarchy geometry, Linux tray bitmaps, macOS fallback and provenance record:

```sh
python3 -B scripts/export-helper-icons.py
python3 -B -m unittest scripts.test_helper_icons
```

The pinned resvg exporter uses the colour mark for PNG/ICO and the monochrome mark for macOS templates. The branding workflow checks generated files against Git. Normal Cargo builds use the committed icons and do not require Node. Keep font and demo attributions with their assets; see [acknowledgements](../ACKNOWLEDGEMENTS.md).

## Preview and validate

```bash
python -B scripts/check-website.py --serve
```

Open the printed URL. The preview stages pages, assets and install/remove scripts
with the publisher's `copy_site_assets` function, serving the same files at `/`
and `/klicky/`. Unknown paths return the branded page with HTTP 404 status;
the 404 page's root-relative links work in this preview. Signed archive/package
downloads are not staged, and no installer is executed. Restart the preview after
editing templates or assets to refresh its staged copy. Stop with Ctrl+C.

```bash
python -B scripts/check-docs.py
python -B -m unittest scripts/test_apt_repository.py
```

For browser QA, install Python Playwright and Chromium once:

```bash
python -m pip install playwright
python -m playwright install chromium
python -B scripts/check-website.py
```

The checker exercises landing, field guide and changelog at 320, 360, 768 and 1440px in light/dark mode: overflow, fragment links, keyboard focus, disclosures, real image loading, native audio and reduced motion. It validates the changelog template markers separately from the note text, because a note may mention a marker literally. Screenshots go to ignored `target/website-review`. A local axe-core bundle at `target/website-review/axe.min.js` enables the WCAG audit. The tool is not shipped with the website.

To rebuild sound examples:

```bash
python tools/website/export-previews.py
```

Use `--ffmpeg /path/to/ffmpeg` if needed. Preview normalization uses the app's 85 percent peak target, 6x gain cap and no-attenuation rule: already-loud slices keep gain 1, and silence stays silent. The exporter still converts to mono at 44.1 kHz, sequences seven keys at level 0.8, clips the mixed timeline, fades the end and encodes MP3. These are offline listening examples, not identical runtime output or physical typing measurements. No microphone recording is made.

## Publication

The Pages/APT workflow rebuilds the complete signed archive, verifies retained package history and keeps CNAME. Do not deploy the landing HTML alone or replace this with a generic static-site workflow. See [APT maintenance](MAINTAINING_APT.md).

The custom-domain CNAME points to `muneer320.github.io`; GitHub Pages must retain the same domain and HTTPS setting. Installation endpoints are `/install.sh` and `/install.ps1`; removal uses `/uninstall.sh` and `/uninstall.ps1`.

Publishing website changes does not publish application releases or update installed icons. Keep version/download wording aligned with real release assets. The APT release-event path skips prereleases, and candidate builds do not publish a release.

## Search metadata

The pages contain canonical URLs, a sitemap, crawlable links and SoftwareApplication/Person structured data. Keep these consistent with visible product and installation information. Use the shared social poster and relative asset paths so links work on both the custom domain and GitHub Pages.

Google's [search and AI-feature guidance](https://developers.google.com/search/docs/appearance/ai-features) covers crawlability and helpful content; no special AI schema is required. Keep ratings, performance figures and package-manager availability grounded in the released product.
