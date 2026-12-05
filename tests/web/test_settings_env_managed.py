"""#231: a setting an ``ALC_*`` variable manages is never written back.

README promises that an environment variable "wins over the file and is never
written back to it". Each rule is proved through the Settings form, the go-live
confirmation and the settings file on disk.
"""
from __future__ import annotations

import json

from almali_library_curator.config import load_settings
from test_destructive_path import flashes


def stored(app) -> dict:
    return json.loads((app.config['SETTINGS'].config_dir / 'settings.json').read_text())


def test_saving_settings_keeps_environment_values_out_of_the_file(app, client, conn, monkeypatch):
    before = stored(app)
    monkeypatch.setenv('ALC_DRY_RUN', 'false')
    monkeypatch.setenv('ALC_PLEX_BASE_URL', 'http://env-plex:32400')

    response = client.post('/settings', data={'grace_days': '10', 'dry_run': 'false'})

    assert response.status_code == 303
    assert flashes(client) == ['web.flash.settings_saved']
    after = stored(app)
    assert after['dry_run'] == before['dry_run'] is True
    assert after['plex_base_url'] == before['plex_base_url']
    assert after['grace_days'] == 10
    # Removing the variable goes back to the stored dry run, as README says.
    assert load_settings(app.config['SETTINGS'].config_dir, env={}).dry_run is True


def test_go_live_under_an_environment_dry_run_neither_claims_it_nor_stores_it(
        app, client, conn, monkeypatch):
    monkeypatch.setenv('ALC_DRY_RUN', 'true')
    before = stored(app)

    page = client.post('/settings', data={'dry_run': 'false', 'grace_days': '8'})
    assert page.status_code == 303
    assert 'id="dry-run-off-heading"' not in page.get_data(as_text=True)
    assert flashes(client) == ['web.flash.settings_saved']

    response = client.post('/settings/dry-run/confirm',
                           data={'dry_run': 'false', 'grace_days': '9'})

    assert response.status_code == 303
    # Both saves say "Settings saved"; neither says the deletions are live.
    assert flashes(client) == ['web.flash.settings_saved', 'web.flash.settings_saved']
    after = stored(app)
    assert after['dry_run'] == before['dry_run'] is True
    assert after['grace_days'] == 9
    assert load_settings(app.config['SETTINGS'].config_dir).dry_run is True


def test_a_managed_setting_is_shown_disabled_and_names_its_variable(app, client, conn, monkeypatch):
    monkeypatch.setenv('ALC_DRY_RUN', 'true')
    monkeypatch.setenv('ALC_GRACE_DAYS', '21')

    html = client.get('/settings').get_data(as_text=True)

    for name, variable in (('dry_run', 'ALC_DRY_RUN'), ('grace_days', 'ALC_GRACE_DAYS')):
        control = html.split(f'id="field-{name}"', 1)[1].split('>', 1)[0]
        assert ' disabled' in control, control
        assert f'{name}-managed' in control
        assert (f'id="{name}-managed">' in html
                and f'Set by the {variable} environment variable' in html)
    # A setting no variable manages stays editable.
    control = html.split('id="field-collection_name"', 1)[1].split('>', 1)[0]
    assert ' disabled' not in control


def test_without_environment_variables_a_save_still_stores_every_submitted_field(
        app, client, conn):
    response = client.post('/settings', data={
        'grace_days': '12', 'collection_name': 'Bye soon', 'radarr_deletes': 'true',
        'excluded_users': 'Marc',
    })

    assert response.status_code == 303
    assert flashes(client) == ['web.flash.settings_saved']
    after = stored(app)
    assert after['grace_days'] == 12
    assert after['collection_name'] == 'Bye soon'
    assert after['radarr_deletes'] is True
    assert after['excluded_users'] == ['Marc']
    assert after['dry_run'] is True
