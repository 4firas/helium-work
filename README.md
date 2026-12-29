# helium-work

`hw` searches the web and reads links or local files from the terminal. Give it a URL and it tries a plain request first. If the page needs JavaScript or a login, it can use your running Helium browser in a background tab.

```sh
hw find "Oman tide tables" -n 5
hw read 2 --outline
hw read 2 --filter "Muscat"
hw read ./report.pdf --pages 4-6 --save-images ./figures
```

## Setup

Built for macOS. You'll need Node.js 22.12 or newer, npm and [uv](https://docs.astral.sh/uv/). The checkout pins Python 3.12. macOS Vision handles OCR, and Quick Look helps with older Office files.

```sh
git clone https://github.com/4firas/helium-work.git
cd helium-work
uv sync --locked
npm ci
./hw read ./README.md --outline
npm test
```

`./hw` and `./helium-work` run the same file. To use `hw` from other directories, add this checkout to your `PATH`, or link the executable into a directory already on it:

```sh
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/helium-work" "$HOME/.local/bin/hw"
```

The link command leaves an existing `hw` in place. Neither dependency install sets up a browser profile or starts a service.

### Browser options

- **Direct reads** work without a browser. Use `--http` to stick to this route.
- **Headless reads and screenshots** use [Helium](https://helium.computer/) in `/Applications`. The npm dependency is `playwright-core`, which uses the installed app. `--anon` keeps reads out of your paired session.
- **Signed-in reads** use the OpenCode Browse CLI and its paired extension in an already running Helium profile. Check `browse status` if you use this route. `--live` requests it explicitly. A live visit can show up in your account activity.
- **Onion reads** require Tor (`brew install tor`). `.onion` addresses and explicit `--tor` requests use Tor separately from your signed-in session. JavaScript is off by default on that route. A Tor process started by `hw` stops after 15 idle minutes.

`hw doctor` reports available components. A missing paired browser, test profile or Tor installation is a warning. The offline tests use local files and a loopback server.

## Reading

```sh
hw read https://example.org https://example.net
hw find "web accessibility" --site w3.org --read 2 --outline
hw read ./guide.md --filter "installation" --out section.txt
hw read ./budget.xlsx --pages 1,3 --json
hw read ./presentation.pptx --pages 2-4
hw read https://example.org --links --images
hw read https://example.org --raw --http --out page.html
```

`--outline` lists headings and document parts. `--filter` matches heading text and keeps subsections. If no heading matches, you get matching lines with context. Combine the flags to search just the headings. Shortening a read leaves the full cached text intact.

The default preview is 20,000 characters per page. Use `--max 0` for the full extracted text or `--out` to save one result. `--raw --http --out` saves the response body, including binary files.

For PDFs, scans, tables and charts, check the notes at the end. They tell you which pages used OCR and when a table only supplied some rows. `--save-images` saves figures, chart screenshots or PDF pages. Use `--pages` to zoom in on a few pages at a time. OCR can confuse similar characters. A site can still require a login or refuse a visit.

## Browser checks

```sh
hw shot https://example.org page.png --full --anon
hw css https://example.org h1 color,fontSize --anon
hw before-after before.png after.png comparison.png
hw status
hw prune --dry-run
```

`hw login <url>` opens a separate test profile. Only use `--profile` with a dedicated test directory. `hw daemon start` keeps a headless instance warm for repeated checks; `hw daemon stop` shuts it down. Keep its debugging address private.

`hw eval` and `hw script` run code you supply. `hw gh-upload` uploads files through GitHub's PR editor without posting a comment. Use a full PR URL or `--repo owner/name`, and `--dry-run` to check the destination first.

## Privacy and configuration

Search terms go to search providers. Web search uses Parallel and DuckDuckGo with Exa as a fallback. Picture search uses Bing and onion search uses Ahmia over Tor. A failed public page may be looked up in the Internet Archive. Use `--http` for a direct request without browser or archive fallback.

`~/Library/Caches/helium-work` holds route choices, recent result URLs, temporary profiles and short-lived page copies. Normal reads can reuse a page for 60 seconds; `--fresh` skips the lookup. Local files, raw responses and Tor page bodies are excluded from the page cache. Saved output may contain private information. A download started by the paired browser can stay in Downloads.

| Variable | Purpose |
| --- | --- |
| `HELIUM_WORK_BIN` | Helium executable for headless use |
| `HELIUM_WORK_BROWSE` | Paired `browse` executable, default `~/.local/bin/browse` |
| `HELIUM_WORK_PYTHON` | Python executable with the reader dependencies, default `.venv/bin/python` in this checkout |
| `HELIUM_WORK_PLAYWRIGHT` | Optional path to a `playwright-core` package |
| `HELIUM_WORK_PROFILE` | Dedicated test profile, default `~/Library/Application Support/helium-work/profile` |
| `HELIUM_WORK_TEST_HOSTS` | Comma-separated test domains to read fresh and apply telemetry blocking to in headless checks |

Run `hw --help` for all commands. The [agent guide](skills/helium-work/SKILL.md) has a shorter reference.

## Credits

The outline, section filtering, frame handling and partial table notices were inspired by [helium-bridge](https://github.com/lostf1sh/helium-bridge) and its [Ardia](https://github.com/ardia-browser/plugins) reader. `hw` runs independently of `hb`.
