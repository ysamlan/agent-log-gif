# Contributing

## Setup

```bash
git clone https://github.com/ysamlan/agent-log-gif.git
cd agent-log-gif
uv sync
uv run playwright install chromium  # for browser tests
```

## Running

```bash
uv run agent-log-gif --help          # CLI help
uv run agent-log-gif json session.jsonl -o test.gif  # test a session
```

## Testing

```bash
just test          # run all tests
just test-v        # verbose output
just lint          # auto-fix linting + formatting (Python + HTML)
just lint-check    # check only (CI mode)
just --list        # all available commands
```

Or directly:

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run djhtml --tabwidth=2 --check web/
```

## TDD workflow

Write a failing test, watch it fail, then make it pass. Commits should bundle test + implementation + doc changes together.

Linting runs automatically via a git pre-commit hook.

## Project structure

```
src/agent_log_gif/
├── __init__.py      # CLI commands and pipeline
├── parsers.py       # Session file parsing (Claude JSON/JSONL, Codex JSONL)
├── session.py       # Local session discovery and summaries
├── analysis.py      # Conversation analysis (tool stats, commits, repos)
├── timeline.py      # Replay event model (loglines → typed events)
├── theme.py         # Terminal theme (Dracula colors, font, dimensions)
├── renderer.py      # Pillow frame renderer (2x SSAA, title bar chrome)
├── animator.py      # Typing + spinner animation engine
├── spinner.py       # Spinner frame data and verb list
├── frame_store.py   # Compressed frame storage (pyzstd, zlib fallback)
├── web.py           # API session fetching (best-effort)
├── backends/
│   ├── gif.py       # GIF assembly + gifsicle optimization
│   ├── video.py     # MP4/AVIF via ffmpeg
│   └── audio.py     # Music mixing via ffmpeg
└── fonts/           # Bundled DejaVu Sans Mono

web/                 # Static web UI (GitHub Pages)
├── index.html       # Single-page app (drag-drop + compose)
├── worker.js        # Web Worker (Pyodide + Pillow + gifsicle.wasm)
├── pipeline.py      # Python pipeline for Pyodide
├── agent_log_gif.zip  # Built by scripts/build_web.sh (not checked in)
└── lib/gifsicle/    # gifsicle compiled to WASM (from gifsicle-bin releases)
    ├── gifsicle.js    # Emscripten JS loader
    └── gifsicle.wasm  # Compiled binary (~233 KB)
```

### GIF encoding

Pass the compressed `FrameStore` directly to `save_gif`. The encoder reads frame
delays up front and decompresses images as Pillow requests them. A loop offset
rotates the delays and the order of reads together. Other iterables are buffered
because they may only be readable once.

## Dependencies

Python dependencies are in `pyproject.toml`. GIF optimization via gifsicle is included automatically via the [gifsicle-bin](https://github.com/ysamlan/gifsicle-bin) dependency.
`gifsicle-bin` provides a convenience for installing `gifsicle`, but we invoke it via `subprocess.run` (keeping it at arms-length). We skip final optimization if `gifsicle-bin` is missing (eg unsupported platforms).
Optional system tool: `ffmpeg` (MP4/AVIF/audio).

## Web UI

The web UI runs the rendering pipeline entirely client-side using [Pyodide](https://pyodide.org) (Python in WebAssembly). Users drop a session file or compose a dialog, and get a GIF back without any server. Uses WASM from <a href="https://simonwillison.net/guides/agentic-engineering-patterns/gif-optimization/">Simon Willison</a> to provide `gifsicle` optimization in the browser. We use a separate worker for gifsicle to preserve the same arms-length behavior as the CLI (keeping the GPLv2 code invoked by basically piping the output gif through it and retrieving the optimized gif afterwards).

### Local development

```bash
just serve           # builds the zip bundle and starts http://localhost:8000
```

The `agent_log_gif.zip` bundle is built from `src/agent_log_gif/` excluding CLI-only modules (`__init__.py`, `session.py`, `web.py`, `analysis.py`, video/audio backends). The web `pipeline.py` stubs the package's `__init__.py` and `click` at runtime so the pure-Python submodules can be imported directly in Pyodide.

### How it works

1. **index.html** — tabbed UI (file upload or compose dialog), sends JSONL to the pipeline Web Worker
2. **worker.js** (Apache 2.0) — runs as a module worker, imports Pyodide and loads Pillow from the Pyodide distribution, unpacks the source bundle, runs the pipeline, then delegates GIF optimization to the gifsicle sub-worker via `postMessage`. The browser's Pillow version is independent of `uv.lock`. Run `just test-web-full` when updating the CDN version.
3. **pipeline.py** — reimplements `_session_to_media()` for Pyodide (stubs click, uses `parallel=1`, smaller defaults: 72x16 terminal, 10 max turns)
4. **gifsicle-worker.js** (GPL boundary) — dedicated Web Worker that loads gifsicle.wasm in a separate execution context and optimizes the GIF (~37-50% additional size reduction). Communicates solely via serialized `ArrayBuffer` messages, mirroring the CLI's `subprocess.run()` separation.

The latest valid submission wins across uploads, Compose and shared links. The page
tracks the request from the start of file reading or link decoding and ignores
late completions. Submitting while a render is running terminates its worker
and starts a fresh runtime, so two jobs never share Python globals, output
paths or optimizer callbacks. Completed renders leave the worker warm. The
download name and share options come from the render that produced the GIF.
An unsupported file extension or empty Compose form leaves an in-progress
render or completed download intact.

The worker shares one startup promise until Python, Pillow and the rendering
pipeline are ready. A failed startup discards the worker. Submitting again starts
fresh without reloading the page. Ordinary render errors keep the runtime warm.

The rendering worker keeps the original GIF while gifsicle works on a copy.
It uses smaller output only after a successful exit, a GIF header and trailer
check, and a preview decode. If optimization fails, the original stays available
for download and the next render retries with a new optimizer worker.

### Rebuilding the web bundle

```bash
just build-web       # or: bash scripts/build_web.sh
```

This creates `web/agent_log_gif.zip` from `src/`. The zip is not checked into git — it's built in CI by the GitHub Pages deploy workflow.

### Deployment

GitHub Pages deploys automatically on push to `main` via `.github/workflows/pages.yml`. The workflow fetches gifsicle WASM from npm, runs `build_web.sh`, then deploys the `web/` directory.

To enable: go to repo **Settings → Pages → Source** and select **"GitHub Actions"**.

PyPI publishing runs from `.github/workflows/publish.yml` when a GitHub release is published. That workflow mirrors CI: non-browser tests run across the Python matrix, while Playwright browser tests run once on Ubuntu/Python 3.13 before publish.

## Updating GitHub Actions

GitHub Actions should be updated using [actions-up](https://github.com/jdx/actions-up) so we get deterministic pinned versions with a cooldown period. Dependabot handles security updates separately.

```bash
just update-actions
```

## Updating gifsicle WASM

The gifsicle WASM artifacts (`gifsicle.js` + `gifsicle.wasm`) are built by [gifsicle-bin](https://github.com/ysamlan/gifsicle-bin) CI and published to npm as [`gifsicle-wasm`](https://www.npmjs.com/package/gifsicle-wasm). The WASM build approach is based on [Simon Willison's gifsicle WASM work](https://github.com/simonw/tools) ([blog post](https://simonwillison.net/guides/agentic-engineering-patterns/gif-optimization/)).

The compiled artifacts are checked into `web/lib/gifsicle/` (~310 KB total) so local dev works without extra setup.

To update (e.g., after a new gifsicle-bin release):

1. **Update the native dependency** in `pyproject.toml` (for example, `gifsicle-bin>=1.100.0`) and run `uv lock --upgrade-package gifsicle-bin`.

2. **Bump `gifsicle-wasm`** in `package.json` to the same version, then:
   ```bash
   just install-js
   ```

3. **Test** — run `just serve`, drop a file, verify the GIF output and gifsicle savings percentage look reasonable.

4. **Commit** both manifests, `uv.lock`, `bun.lock`, and the updated `gifsicle.js` and `gifsicle.wasm`.

The Pages deployment installs the npm dependency with Bun and copies its assets into the site. Check that the installed files match the checked-in copies before merging.

### Bundled assets

| Asset | License | File |
|-------|---------|------|
| DejaVu Sans Mono font | Bitstream Vera | `fonts/DejaVuSansMono-LICENSE.txt` |
| 484 color schemes ([iTerm2-Color-Schemes](https://github.com/mbadolato/iTerm2-Color-Schemes)) | MIT | `color_schemes_LICENSE.txt` |
| [gifsicle WASM](https://simonwillison.net/guides/agentic-engineering-patterns/gif-optimization/) (from [kohler/gifsicle](https://github.com/kohler/gifsicle)) | GPL v2 | `web/lib/gifsicle/` |

Run `just licenses` to regenerate the Python dependency license audit.
