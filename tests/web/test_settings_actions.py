"""Validated settings saves are atomic and exclude all credential inputs."""
from dataclasses import replace
from html import unescape
import json
import re

import pytest
from flask import template_rendered

from almali_library_curator.config import save_settings
from almali_library_curator.i18n import SUPPORTED_LOCALES, translate


def test_settings_save_reloads_on_next_request_and_thresholds_reach_scan(client, app):
    from almali_library_curator.web.resources import get_settings
    from almali_library_curator.scan import ScanRunner
    submitted = {
        'grace_days': '30', 'minimum_rating': '9.1', 'scan_time': '07:45',
        'collection_name': 'Farewell', 'dry_run': 'false', 'rating_protection_enabled': 'false',
        'protected_libraries': 'Movies, Shows', 'excluded_users': 'Guest',
        'never_watched_months': '9',
        'running_series_finished_seasons_months': '4',
    }
    # #64: turning dry run off asks first; the panel's own button saves it all.
    asking = client.post('/settings', data=submitted)
    assert asking.status_code == 200
    confirm_action = re.search(r'<form class="settings-form" method="post" action="([^"]+)"',
                               asking.get_data(as_text=True)).group(1)
    response = client.post(unescape(confirm_action), data=submitted)
    assert response.status_code == 303
    with client.session_transaction() as session:
        assert session['_flashes'][-1][1] == 'web.flash.dry_run_off'
    with app.test_request_context('/'):
        loaded = get_settings()
        assert loaded.grace_days == 30 and loaded.minimum_rating == 9.1
        assert loaded.scan_time == '07:45' and loaded.collection_name == 'Farewell'
        assert loaded.dry_run is False and loaded.rating_protection_enabled is False
        assert loaded.protected_libraries == ('Movies', 'Shows') and loaded.excluded_users == ('Guest',)
        assert loaded.thresholds.never_watched_months == 9
        assert loaded.thresholds.running_series_finished_seasons_months == 4
    seen = []
    def factory(conn, settings, *args):
        seen.append(settings.thresholds.never_watched_months)
        return {name: lambda: {} for name in ('sync', 'enrichment', 'detection', 'recheck', 'deletion')}
    report = ScanRunner(app.config['SETTINGS'], steps_factory=factory).run('manual')
    assert report.status == 'finished' and seen == [9]


@pytest.mark.parametrize('field,value,key', [
    ('grace_days', '2', 'grace_range'), ('grace_days', '61', 'grace_range'),
    ('grace_days', 'abc', 'grace_range'),
    ('minimum_rating', '-1', 'rating_range'), ('minimum_rating', '11', 'rating_range'),
    ('minimum_rating', 'nan', 'rating_range'), ('minimum_rating', 'inf', 'rating_range'),
    ('scan_time', '25:00', 'scan_time'), ('scan_time', '6:00', 'scan_time'),
    ('collection_name', '   ', 'collection_required'),
    ('never_watched_months', '0', 'threshold_range'), ('stalled_series_months', '-1', 'threshold_range'),
    ('everyone_finished_months', '1.5', 'threshold_range'),
    ('running_series_finished_seasons_months', '0', 'threshold_range'),
    ('running_series_finished_seasons_months', 'abc', 'threshold_range'),
    ('dry_run', 'nonsense', 'boolean'), ('rating_protection_enabled', 'nonsense', 'boolean'),
    ('plex_token', 'never-save', 'secrets_unsupported'), ('radarr_api_key', 'never-save', 'secrets_unsupported'),
])
def test_invalid_settings_change_nothing_and_rerender_with_error(client, app, field, value, key):
    path = app.config['SETTINGS'].config_dir / 'settings.json'
    before = path.read_bytes()
    captured = []
    def record(sender, template, context, **kwargs):
        captured.append(context['model'])
    with template_rendered.connected_to(record, app):
        response = client.post('/settings', data={'grace_days': '30', field: value})
    assert response.status_code == 400
    assert path.read_bytes() == before
    assert captured[-1].errors[field] == 'web.form.' + key
    assert 'never-save' not in repr(captured[-1])


@pytest.mark.parametrize('grace', ['3', '60'])
def test_grace_boundary_values_are_accepted(client, grace):
    assert client.post('/settings', data={'grace_days': grace}).status_code == 303


def test_an_unknown_rating_source_is_refused_and_changes_nothing(client, app):
    path = app.config['SETTINGS'].config_dir / 'settings.json'
    before = path.read_bytes()

    response = client.post('/settings', data={'rating_source': 'imdb'})

    assert response.status_code == 400
    assert translate('web.form.rating_source_invalid', 'en') in response.get_data(as_text=True)
    assert path.read_bytes() == before


@pytest.mark.parametrize('value', ['critic', 'audience', 'highest'])
def test_each_known_rating_source_is_saved(client, app, value):
    from almali_library_curator.config import load_settings

    assert client.post('/settings', data={'rating_source': value}).status_code == 303
    saved = load_settings(app.config['SETTINGS'].config_dir, env={})

    assert saved.rating_source == value


@pytest.mark.parametrize('locale', SUPPORTED_LOCALES)
def test_the_settings_screen_shows_the_rating_source_in_each_language(client, locale):
    from markupsafe import Markup

    page = ' '.join(Markup(client.get(f'/settings?lang={locale}')
                           .get_data(as_text=True)).striptags().split())

    assert translate('settings.rating_source', locale) in page
    for choice in ('critic', 'audience', 'highest'):
        assert translate(f'settings.rating_source.{choice}', locale) in page


def test_a_corrupt_settings_file_shows_a_warning_banner_on_every_page(client, app):
    config_dir = app.config['SETTINGS'].config_dir
    path = config_dir / 'settings.json'
    original = b'not json{{{'
    path.write_bytes(original)

    for page in ('/', '/history'):
        html = client.get(page).get_data(as_text=True)
        assert re.search(r'<div class="settings-banner" role="alert">', html), page
        assert translate('settings.file_unreadable', 'en') in html, page

    # The banner reports the damage; it never rewrites the damaged bytes.
    assert path.read_bytes() == original


def test_a_wrong_typed_protection_value_shows_a_banner_naming_the_key(client, app):
    # A wrong-typed protection value falls back to its default, which widens
    # what deletion may touch. That is not a refusal, but it is never silent.
    from almali_library_curator.web.resources import get_settings

    path = app.config['SETTINGS'].config_dir / 'settings.json'
    path.write_text(json.dumps({'protected_libraries': 'Movies'}))

    html = client.get('/').get_data(as_text=True)

    assert re.search(r'<div class="settings-banner" role="alert">', html), html
    page = ' '.join(unescape(html).split())
    assert translate('settings.invalid_keys', 'en').replace(
        '{keys}', 'protected_libraries') in page
    with app.test_request_context('/'):
        assert get_settings().protected_libraries == ()


def test_a_valid_settings_file_shows_no_settings_banner(client):
    for page in ('/', '/history'):
        assert 'settings-banner' not in client.get(page).get_data(as_text=True), page


def test_saving_the_settings_form_repairs_the_values_and_clears_the_banner(client, app):
    path = app.config['SETTINGS'].config_dir / 'settings.json'
    path.write_text(json.dumps({'protected_libraries': 'Movies'}))
    assert 'settings-banner' in client.get('/').get_data(as_text=True)

    response = client.post('/settings', data={'protected_libraries': 'Movies, Shows'})

    assert response.status_code == 303
    assert 'settings-banner' not in client.get('/').get_data(as_text=True)
    saved = json.loads(path.read_text())
    assert saved['protected_libraries'] == ['Movies', 'Shows']


def test_saving_the_settings_form_also_repairs_a_wrong_typed_key_the_form_does_not_edit(
        client, app):
    """#231 x #232: a save stores only the keys the form edits, yet the banner
    promises that saving repairs every key it names, so those are stored too."""
    path = app.config['SETTINGS'].config_dir / 'settings.json'
    path.write_text(json.dumps({'plex_timeout_seconds': 'slow', 'grace_days': 7}))
    assert 'plex_timeout_seconds' in client.get('/').get_data(as_text=True)

    response = client.post('/settings', data={'grace_days': '9'})

    assert response.status_code == 303
    assert 'settings-banner' not in client.get('/').get_data(as_text=True)
    saved = json.loads(path.read_text())
    assert isinstance(saved['plex_timeout_seconds'], float)
    assert saved['grace_days'] == 9


def test_saving_settings_over_a_corrupt_file_is_reported_and_keeps_the_bytes(client, app):
    path = app.config['SETTINGS'].config_dir / 'settings.json'
    original = b'not json{{{'
    path.write_bytes(original)

    response = client.post('/settings', data={'grace_days': '30'})

    assert response.status_code == 303
    with client.session_transaction() as session:
        assert session['_flashes'][-1][1] == 'web.flash.settings_file_unreadable'
    assert path.read_bytes() == original
    assert not (path.parent / 'settings.json.bak').exists()
