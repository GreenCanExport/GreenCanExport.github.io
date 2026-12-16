# GreenCanExport

India-based export sourcing and buyer-connection website for sugarcane bagasse food packaging.

## Live site

**https://greencanexport.github.io/**

## Repositories

| Repo | Purpose |
|---|---|
| `GreenCanExport/GreenCan` | Primary development repo |
| `GreenCanExport/GreenCanExport.github.io` | GitHub Pages hosting repo |

## Project structure

```
index.html          Main landing page
inquiry.html        Dedicated enquiry form page
styles.css          All styles (single file)
script.js           Navigation, form logic, URL pre-fill, fallbacks
assets/images/      Product and hero images
app.py              Backend (FastAPI) — local/server use only
.venv/              Python virtual environment
```

## Pushing updates

```bash
git add .
git commit -m "your message"

GIT_SSH="e:/GreenCan/.venv/ssh/git-ssh.cmd" git push pages main   # → greencanexport.github.io
GIT_SSH="e:/GreenCan/.venv/ssh/git-ssh.cmd" git push origin main  # → GreenCanExport/GreenCan
```

GitHub Pages rebuilds automatically within ~30 seconds of every push.

## Git identity (this project)

- **Account:** GreenCanExport (github.com/GreenCanExport)
- **Email:** 222042842+GreenCanExport@users.noreply.github.com
- **SSH key:** `.venv/ssh/id_ed25519`

## Notes

- `.nojekyll` is present so GitHub Pages serves `assets/` correctly.
- The enquiry form's direct-submit button requires the FastAPI backend (`uvicorn app:app`). On static hosting it falls back gracefully to WhatsApp and Copy options.
- The two large PNGs (`hero-packaging.png`, `product-range-overview.png`) are ~2 MB each — consider compressing them when optimising load time.
