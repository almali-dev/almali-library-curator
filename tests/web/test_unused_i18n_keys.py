"""S9 (AUD-016): every catalog key is rendered by some template or code.

The i18n tests prove the three catalogs carry the same keys
(``test_the_three_catalogs_hold_exactly_the_same_keys``) and that a handful of
field-test keys exist in all three. Nothing proved a key is ever read: adding
an unused key to all three catalogs left the suite green, so the catalogs could
drift away from the templates for ever.

This guard reads the catalogs and every source file of the app and of the
suite, and fails when a key is read by nothing. A key is read when it appears
as a quoted literal (``t('item.library')``, ``label_key='nav.candidates'``), or
when its base is passed to ``plural()`` (``plural(count, 'summary.items')``
reads ``summary.items.one`` or ``summary.items.other``), or when a run-time
key builder in the allowlist below can produce it.

The allowlist is deliberately explicit: each entry names the expression that
builds the rest of the key, and an entry that hides no key fails its own test,
so a stale allowance shows up instead of quietly covering a dead key.
"""
from __future__ import annotations

from pathlib import Path
import re

from almali_library_curator.i18n import SUPPORTED_LOCALES, load_catalogs

ROOT = Path(__file__).resolve().parents[2]
GUARD = Path(__file__).resolve()
CATALOG_DIR = ROOT / 'almali_library_curator' / 'i18n'
SOURCE_ROOTS = (ROOT / 'almali_library_curator', ROOT / 'tests')
SOURCE_SUFFIXES = ('.py', '.html', '.js')

#: A quoted literal that reads like a key: lower-case, dot-separated segments.
#: URLs and CSS selectors carry other characters, so they never match.
LITERAL = re.compile(r"""(['"])([a-z][a-z0-9_\-]*(?:\.[a-z0-9_\-]+)+)\1""")

#: The keys the source builds at run time, as whole-key patterns: the rest of
#: the key only exists when the page renders, so the guard accepts every key a
#: builder can produce. Each entry names the expression that builds it, and the
#: pattern is as narrow as that expression: ``error.<kind>.title`` covers the
#: error pages and nothing else.
DYNAMIC_KEY_PATTERNS = {
    r'badge\.[a-z0-9_]+': "macros/ui.html: t('badge.' ~ kind)",
    r'category\.[a-z0-9_]+': "library.html: label_key='category.' ~ id",
    r'connections\.[a-z0-9_]+\.key_help':
        "_services.html: t('connections.' ~ service.name ~ '.key_help')",
    r'connections\.host\.[a-z0-9_]+': "views.py: f'connections.host.{field}'",
    r'connections\.status\.[a-z0-9_]+': "_services.html: t('connections.status.' ~ status)",
    r'csv\.event\.[a-z0-9_]+': "routes.py: translate(f'csv.event.{name}', locale)",
    r'detection\.month\.[0-9]+': "text.py: translate(f'detection.month.{month}', locale)",
    r'detection\.reason\.never_watched\.[a-z0-9_]+':
        'engine.py: f"detection.reason.never_watched.{unit}"',
    r'detection\.reason\.pending\.[a-z0-9_]+':
        'engine.py: f"detection.reason.pending.{variant}"',
    r'detection\.reason\.stalled\.[a-z0-9_]+':
        'engine.py: f"detection.reason.stalled.{variant}"',
    r'duplicates\.marker\.[a-z0-9_]+': "duplicates.html: t('duplicates.marker.' ~ marker)",
    r'error\.[a-z0-9_]+\.message': "error.html: t('error.' ~ kind ~ '.message')",
    r'error\.[a-z0-9_]+\.title': "error.html: t('error.' ~ kind ~ '.title')",
    r'history\.outcome_[a-z0-9_]+': "history.html: t('history.outcome_' ~ outcome)",
    r'leaving\.recheck_status\.[a-z0-9_]+':
        "library.html: t('leaving.recheck_status.' ~ status)",
    r'locale\.[a-z]+': "base.html: t('locale.' ~ language)",
    r'protection\.kind\.[a-z0-9_]+': "library.html: t('protection.kind.' ~ kind)",
    r'removal\.cancel\.[a-z0-9_]+': 'engine.py: f"removal.cancel.{code}"',
    r'removal\.failed\.[a-z0-9_]+': 'deletion.py: f"removal.failed.{code}"',
    r'scan\.step\.[a-z0-9_]+': "views.py: translate('scan.step.' + failed, locale)",
    r'settings\.help\.[a-z0-9_]+': "settings.html: t('settings.help.' ~ name)",
    r'settings\.rating_source\.[a-z0-9_]+':
        "settings.html: t('settings.rating_source.' ~ source)",
    r'settings\.threshold\.[a-z0-9_]+': "settings.html: 'settings.threshold.' ~ name",
    r'setup\.checklist\.option\.[a-z0-9_]+': "views.py: f'setup.checklist.option.{name}'",
    r'setup\.state\.[a-z0-9_]+': "_checklist.html: t('setup.state.' ~ step.state)",
    r'setup\.step\.[a-z0-9_]+': "setup.html: t('setup.step.' ~ step)",
    r'sort\.[a-z0-9_]+': "library.html: label_key='sort.' ~ id",
    r'sort\.reversed\.[a-z0-9_]+': "macros/ui.html: t('sort.reversed.' ~ sort.id)",
    r'sources\.disks\.(?:one|other)': "_layout.html: 'sources.disks.' ~ ('one' | 'other')",
    r'sources\.plex\.(?:one|other)': "_layout.html: t('sources.plex.' ~ ('one' | 'other'))",
    r'sources\.unraid_disks\.(?:one|other)':
        "_layout.html: 'sources.unraid_disks.' ~ ('one' | 'other')",
    r'state\.[a-z0-9_]+': "macros/ui.html: t('state.' ~ state)",
    r'type\.[a-z0-9_]+': "library.html: label_key='type.' ~ id",
    r'web\.form\.[a-z0-9_]+': "forms.py: 'web.form.' + key",
}


def source_files():
    """Every source file of the app and of the suite, catalogs and guard aside."""
    for root in SOURCE_ROOTS:
        for path in sorted(root.rglob('*')):
            if path.suffix not in SOURCE_SUFFIXES or not path.is_file():
                continue
            if path.parent == CATALOG_DIR or path == GUARD:
                continue
            yield path


def literals():
    """Every quoted literal of the sources that reads like a translation key."""
    found: set[str] = set()
    for path in source_files():
        text = path.read_text(encoding='utf-8', errors='replace')
        found.update(match.group(2) for match in LITERAL.finditer(text))
    return found


def rendered_keys(catalogs):
    """The keys of ``catalogs`` that some source file, or a builder, reads."""
    keys = set(catalogs['en'])
    quoted = literals()
    used = keys & quoted
    for key in keys:
        base, _, variant = key.rpartition('.')
        if variant in ('one', 'other') and base in quoted:
            used.add(key)
    for pattern in DYNAMIC_KEY_PATTERNS:
        used |= {key for key in keys if re.fullmatch(pattern, key)}
    return used


def test_every_catalog_key_is_rendered_by_some_template_or_code():
    """S9: a key no code reads is dead weight in three catalogs at once."""
    catalogs = load_catalogs()
    rendered = rendered_keys(catalogs)
    unrendered = sorted(set(catalogs['en']) - rendered)
    assert unrendered == [], unrendered


def test_the_guard_flags_a_key_that_nothing_reads():
    """The guard's own calibration: a made-up key is refused, a real one passes."""
    catalogs = {locale: {'app.name': 'Almali', 'no.such_screen': 'x'}
                for locale in SUPPORTED_LOCALES}
    rendered = rendered_keys(catalogs)
    assert 'app.name' in rendered
    assert 'no.such_screen' not in rendered


def test_every_dynamic_allowance_still_covers_a_key():
    """A stale allowance would hide the next dead key, so it fails here."""
    keys = set(load_catalogs()['en'])
    for pattern, source in DYNAMIC_KEY_PATTERNS.items():
        assert any(re.fullmatch(pattern, key) for key in keys), (pattern, source)
