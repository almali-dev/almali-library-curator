# Trimmed Tabler CSS (#218)

`tabler.min.css` is the subset of Tabler v1.0.0-beta20 (MIT, see `LICENSE`)
that the app uses: about 49 kB instead of 548 kB. PurgeCSS kept the rules
whose selectors appear in the app's templates, scripts and Python. The full
upstream file is kept only as a test fixture, at
`tests/fixtures/tabler-1.0.0-beta20.full.min.css`.

To regenerate it after a template change that uses a new Tabler class, run
this from the repository root:

```sh
npx --yes purgecss@6 \
  --css tests/fixtures/tabler-1.0.0-beta20.full.min.css \
  --content 'almali_library_curator/templates/**/*.html' \
            'almali_library_curator/web/templates/**/*.html' \
            'almali_library_curator/static/js/*.js' 'almali_library_curator/**/*.py' \
  --safelist ':root' 'html' 'body' -o /tmp/purge
cp /tmp/purge/tabler-1.0.0-beta20.full.min.css \
  almali_library_curator/static/vendor/tabler/1.0.0-beta20/tabler.min.css
```

`tests/web/test_tabler_trim_browser.py` then draws every screen at 320, 390
and 1280 px with each stylesheet and fails on any pixel that differs.
