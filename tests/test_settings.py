from __future__ import annotations

import json

import pytest

from almali_library_curator.config import ENV_PREFIX, Thresholds, load_settings


@pytest.mark.parametrize("value", ["/data:/media", "/data=/media;/other=/media/other", "= /media", "/data=", "/data=/media,,/other=/media/other", "/data=/media,", "relative=/media", "/data=relative", "/data=/media=extra"])
def test_malformed_path_map_is_visible_and_does_not_change_saved_settings(tmp_path, value):
    path = tmp_path / "settings.json"
    original = b'{"dry_run": true, "plex_path_map": [["/saved", "/media"]]}'
    path.write_bytes(original)
    with pytest.raises(ValueError, match="plex_path_map.*source=target"):
        load_settings(tmp_path, env={"ALC_PLEX_PATH_MAP": value})
    assert path.read_bytes() == original


@pytest.mark.parametrize("value", [["/data"], [["/data", ""]], 17, "/data=/media"])
def test_malformed_stored_path_map_is_not_silently_discarded(tmp_path, value):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"plex_path_map": value}))
    original = path.read_bytes()
    with pytest.raises(ValueError, match="plex_path_map.*source=target"):
        load_settings(tmp_path, env={})
    assert path.read_bytes() == original


def test_malformed_path_map_on_first_run_does_not_create_settings(tmp_path):
    with pytest.raises(ValueError, match="plex_path_map.*source=target"):
        load_settings(tmp_path, env={"ALC_PLEX_PATH_MAP": "/data:/media"})
    assert not (tmp_path / "settings.json").exists()


def test_valid_path_maps_empty_values_and_other_lists_keep_working(tmp_path):
    from almali_library_curator.config import save_settings

    settings = load_settings(tmp_path, env={"ALC_PLEX_PATH_MAP": " /data = /media , /tv = /media/tv ",
                                           "ALC_EXCLUDED_USERS": "one,, two,"})
    assert settings.plex_path_map == (("/data", "/media"), ("/tv", "/media/tv"))
    assert settings.excluded_users == ("one", "two")
    save_settings(settings)
    assert load_settings(tmp_path, env={}).plex_path_map == settings.plex_path_map
    assert load_settings(tmp_path, env={"ALC_PLEX_PATH_MAP": ""}).plex_path_map == ()
    assert load_settings(tmp_path, env={"ALC_PLEX_PATH_MAP": "  "}).plex_path_map == ()


def test_an_upgraded_install_without_rating_source_uses_critic(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"grace_days": 21, "dry_run": False}))

    loaded = load_settings(tmp_path, env={})

    assert loaded.rating_source == "critic"


def test_rating_source_round_trips_and_the_environment_wins(tmp_path):
    from dataclasses import replace

    from almali_library_curator.config import save_settings

    loaded = load_settings(tmp_path, env={})
    assert loaded.rating_source == "critic"
    save_settings(replace(loaded, rating_source="audience"))
    assert load_settings(tmp_path, env={}).rating_source == "audience"
    assert load_settings(tmp_path, env={"ALC_RATING_SOURCE": "highest"}).rating_source == "highest"
    with pytest.raises(ValueError, match="ALC_RATING_SOURCE"):
        load_settings(tmp_path, env={"ALC_RATING_SOURCE": "imdb"})


def test_scan_schedule_defaults_legacy_and_environment(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"scan_interval_hours": 4}))
    loaded = load_settings(tmp_path, env={})
    assert loaded.scan_time == "06:00"
    assert loaded.scheduler_enabled is True
    assert not hasattr(loaded, "scan_interval_hours")
    loaded = load_settings(tmp_path, env={"ALC_SCAN_TIME": "23:05", "ALC_SCHEDULER_ENABLED": "false"})
    assert loaded.scan_time == "23:05"
    assert loaded.scheduler_enabled is False


@pytest.mark.parametrize("value", ["6:00", "24:00", "06:60", "06:00:00", "aa:bb", "06:00\\n"])
def test_scan_time_is_validated(tmp_path, value):
    with pytest.raises(ValueError):
        load_settings(tmp_path, env={"ALC_SCAN_TIME": value})


# -- S14: the curated-library scope ------------------------------------------


def test_curated_libraries_default_to_empty_which_means_every_library(settings):
    assert settings.curated_libraries == ()


def test_curated_libraries_round_trip_through_the_settings_file(tmp_path):
    from almali_library_curator.config import save_settings

    loaded = load_settings(tmp_path, env={"ALC_CURATED_LIBRARIES": "1, 2"})
    assert loaded.curated_libraries == ("1", "2")
    save_settings(loaded)

    reread = load_settings(tmp_path, env={})
    assert reread.curated_libraries == ("1", "2")
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["curated_libraries"] == ["1", "2"]


def test_the_curated_libraries_environment_overrides_the_file(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"curated_libraries": ["1"]}))

    loaded = load_settings(tmp_path, env={"ALC_CURATED_LIBRARIES": "3,4"})

    assert loaded.curated_libraries == ("3", "4")


def test_an_empty_curated_libraries_environment_value_means_the_same_as_unset(tmp_path):
    # S14 rule 1: an explicit empty environment value is ignored, so a
    # stored selection keeps applying exactly as with the variable unset.
    (tmp_path / "settings.json").write_text(json.dumps({"curated_libraries": ["1"]}))

    assert load_settings(tmp_path, env={"ALC_CURATED_LIBRARIES": ""}).curated_libraries == ("1",)
    assert load_settings(tmp_path, env={}).curated_libraries == ("1",)


def test_an_install_upgraded_from_v0_10_0_keeps_curating_every_library(tmp_path):
    # A v0.10.0 settings.json has no curated_libraries key at all.
    (tmp_path / "settings.json").write_text(json.dumps({"grace_days": 21, "dry_run": False}))

    loaded = load_settings(tmp_path, env={})

    assert loaded.curated_libraries == ()


def test_update_settings_file_round_trips_the_curated_selection(tmp_path):
    from almali_library_curator.config import update_settings_file

    load_settings(tmp_path, env={})
    update_settings_file(tmp_path, {"curated_libraries": ["2"]})

    assert load_settings(tmp_path, env={}).curated_libraries == ("2",)


def test_the_scope_rule_treats_an_empty_selection_as_every_library(settings):
    from almali_library_curator import library_scope

    assert library_scope.curated_library_keys(settings) == ()
    assert library_scope.library_is_curated("1", ())
    assert library_scope.library_is_curated("1", ("1",))
    assert not library_scope.library_is_curated("2", ("1",))


def test_the_environment_prefix_is_the_almali_prefix():
    assert ENV_PREFIX == "ALC_"


def test_the_former_environment_prefix_is_no_longer_honoured(tmp_path, monkeypatch):
    monkeypatch.setenv("ALC_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("LCP_DRY_RUN", "0")

    loaded = load_settings()

    assert loaded.dry_run is True


def test_fresh_install_defaults_start_in_dry_run(settings):
    assert settings.dry_run is True
    assert settings.grace_days == 14
    assert settings.collection_name == "Leaving soon"
    assert settings.minimum_rating == 8.0
    assert settings.database_path == settings.config_dir / "almali-library-curator.db"


def test_load_settings_persists_defaults_in_the_config_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("ALC_CONFIG_DIR", str(tmp_path / "config"))

    loaded = load_settings()

    assert loaded.config_dir == tmp_path / "config"
    saved = json.loads((tmp_path / "config" / "settings.json").read_text())
    assert saved["dry_run"] is True
    assert saved["grace_days"] == 14


def test_environment_overrides_the_saved_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ALC_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ALC_DRY_RUN", "0")

    loaded = load_settings()

    assert loaded.dry_run is False


def test_threshold_defaults_match_the_requirements(settings):
    thresholds = settings.thresholds

    assert thresholds.stalled_series_months == 6
    assert thresholds.never_watched_months == 3
    assert thresholds.cancelled_no_viewers_months == 6
    assert thresholds.everyone_finished_months == 1
    assert thresholds.running_series_finished_seasons_months == 3
    assert thresholds.movies_not_rewatched_months == 18


def test_a_saved_threshold_reloads_and_keeps_the_others(tmp_path):
    """#135: the new threshold is stored and read back like every other one."""
    from dataclasses import replace

    from almali_library_curator.config import Settings, Thresholds, save_settings
    from almali_library_curator.scan.settings import load_runtime_settings

    directory = tmp_path / "config"
    settings = Settings(
        config_dir=directory,
        thresholds=replace(Thresholds(), running_series_finished_seasons_months=7),
    )
    save_settings(settings)

    loaded = load_runtime_settings(directory)

    assert loaded.thresholds.running_series_finished_seasons_months == 7
    assert loaded.thresholds.everyone_finished_months == 1
    assert loaded.thresholds.movies_not_rewatched_months == 18


def test_optional_service_settings_default_to_unconfigured(settings):
    assert settings.sonarr_base_url == ""
    assert settings.sonarr_api_key == ""
    assert settings.radarr_base_url == ""
    assert settings.radarr_api_key == ""
    assert settings.tautulli_base_url == ""
    assert settings.tautulli_api_key == ""
    assert settings.tmdb_base_url == ""
    assert settings.tmdb_api_token == ""
    assert settings.media_root == "/media"
    assert settings.unraid_root == ""


def test_service_secrets_come_from_the_environment_and_never_persist(tmp_path, monkeypatch):
    monkeypatch.setenv("ALC_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ALC_SONARR_BASE_URL", "http://sonarr:8989")
    monkeypatch.setenv("ALC_SONARR_API_KEY", "sonarr-secret")
    monkeypatch.setenv("ALC_RADARR_API_KEY", "radarr-secret")
    monkeypatch.setenv("ALC_TAUTULLI_API_KEY", "tautulli-secret")
    monkeypatch.setenv("ALC_TMDB_API_TOKEN", "tmdb-secret")

    loaded = load_settings()
    reread = load_settings()

    assert loaded.sonarr_base_url == "http://sonarr:8989"
    assert loaded.sonarr_api_key == "sonarr-secret"
    assert loaded.radarr_api_key == "radarr-secret"
    assert loaded.tautulli_api_key == "tautulli-secret"
    assert loaded.tmdb_api_token == "tmdb-secret"
    assert reread.sonarr_base_url == "http://sonarr:8989"
    saved = json.loads((tmp_path / "config" / "settings.json").read_text())
    for secret in ("sonarr-secret", "radarr-secret", "tautulli-secret", "tmdb-secret"):
        assert secret not in saved
    for field in ("plex_token", "sonarr_api_key", "radarr_api_key", "tautulli_api_key", "tmdb_api_token"):
        assert field not in saved


# -- S12: the Plex token resolves environment > encrypted store > empty --------

PLEX_TOKEN = "stored-plex-token-ab12"


def test_load_settings_returns_the_stored_plex_token_and_never_persists_it(tmp_path):
    from almali_library_curator import secret_store

    secret_store.store_plex_token(tmp_path, PLEX_TOKEN)
    loaded = load_settings(tmp_path, env={})
    assert loaded.plex_token == PLEX_TOKEN
    assert loaded.plex_token_status == "stored" and loaded.plex_env_managed is False
    assert PLEX_TOKEN not in repr(loaded)
    saved = (tmp_path / "settings.json").read_text()
    assert PLEX_TOKEN not in saved
    assert "plex_token" not in json.loads(saved)
    assert "plex_token_status" not in json.loads(saved) and "plex_env_managed" not in json.loads(saved)


def test_the_environment_token_wins_over_the_stored_token(tmp_path):
    from almali_library_curator import secret_store

    secret_store.store_plex_token(tmp_path, PLEX_TOKEN)
    loaded = load_settings(tmp_path, env={"ALC_PLEX_TOKEN": "env-token"})
    assert loaded.plex_token == "env-token"
    assert loaded.plex_token_status == "environment" and loaded.plex_env_managed is True


def test_the_environment_address_marks_plex_as_environment_managed(tmp_path):
    loaded = load_settings(tmp_path, env={"ALC_PLEX_BASE_URL": "http://plex:32400"})
    assert loaded.plex_base_url == "http://plex:32400" and loaded.plex_env_managed is True


def test_blank_plex_environment_variables_do_not_override(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"plex_base_url": "http://saved:32400"}))
    loaded = load_settings(tmp_path, env={"ALC_PLEX_BASE_URL": "", "ALC_PLEX_TOKEN": "  "})
    assert loaded.plex_base_url == "http://saved:32400"
    assert loaded.plex_env_managed is False and loaded.plex_token == ""


def test_no_token_anywhere_resolves_empty(tmp_path):
    loaded = load_settings(tmp_path, env={})
    assert loaded.plex_token == "" and loaded.plex_token_status == "none"


def test_a_settings_file_cannot_inject_the_token_or_its_status(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps(
        {"plex_token": "file-token", "plex_token_status": "stored", "plex_env_managed": True}))
    loaded = load_settings(tmp_path, env={})
    assert loaded.plex_token == "" and loaded.plex_token_status == "none"
    assert loaded.plex_env_managed is False


@pytest.mark.parametrize("damage", ["corrupt_store", "missing_key", "wrong_key"])
def test_unreadable_secrets_never_stop_loading(tmp_path, caplog, damage):
    import logging

    from cryptography.fernet import Fernet

    from almali_library_curator import secret_store

    secret_store.store_plex_token(tmp_path, PLEX_TOKEN)
    if damage == "corrupt_store":
        (tmp_path / "secrets.json").write_bytes(b"\x00garbage")
    elif damage == "missing_key":
        (tmp_path / "secrets.key").unlink()
    else:
        (tmp_path / "secrets.key").write_bytes(Fernet.generate_key())
    caplog.set_level(logging.INFO)
    loaded = load_settings(tmp_path, env={})
    assert loaded.plex_token == "" and loaded.plex_token_status == "unreadable"
    assert any(record.getMessage() == "secret_store_unreadable" for record in caplog.records)
    assert PLEX_TOKEN not in caplog.text


def test_update_settings_file_changes_only_the_named_key(tmp_path):
    from almali_library_curator.config import update_settings_file

    loaded = load_settings(tmp_path, env={"ALC_DRY_RUN": "0"})
    assert loaded.dry_run is False
    update_settings_file(tmp_path, {"plex_base_url": "http://plex:32400"})
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["plex_base_url"] == "http://plex:32400"
    assert saved["dry_run"] is True  # the environment is never written back
    with pytest.raises(ValueError):
        update_settings_file(tmp_path, {"plex_token": "sentinel-token-x"})
    assert "sentinel-token-x" not in (tmp_path / "settings.json").read_text()


# -- S23: the Plex rate limit suits a server on the local network -------------


def test_the_plex_rate_limit_default_serves_a_lan_server(settings):
    # A full sync asks Plex for thousands of items; the old default of five
    # requests a second turned that into minutes of sleep.
    assert settings.plex_rate_limit_per_second == 20.0


def test_the_environment_rate_limit_wins_over_the_default(tmp_path):
    loaded = load_settings(tmp_path, env={"ALC_PLEX_RATE_LIMIT_PER_SECOND": "2.5"})

    assert loaded.plex_rate_limit_per_second == 2.5


def test_a_stored_rate_limit_wins_over_the_default(tmp_path):
    (tmp_path / "settings.json").write_text(
        json.dumps({"plex_rate_limit_per_second": 3.5})
    )

    loaded = load_settings(tmp_path, env={})

    assert loaded.plex_rate_limit_per_second == 3.5


# -- S15 rule 2: the two deletion switches ------------------------------------


def test_both_arr_deletion_switches_default_to_on(tmp_path):
    loaded = load_settings(tmp_path, env={})
    assert (loaded.radarr_deletes, loaded.sonarr_deletes) == (True, True)
    stored = json.loads((tmp_path / "settings.json").read_text())
    assert (stored["radarr_deletes"], stored["sonarr_deletes"]) == (True, True)


def test_the_deletion_switches_round_trip_and_the_environment_wins(tmp_path):
    from almali_library_curator.config import update_settings_file

    update_settings_file(tmp_path, {"radarr_deletes": False})
    loaded = load_settings(tmp_path, env={})
    assert (loaded.radarr_deletes, loaded.sonarr_deletes) == (False, True)
    loaded = load_settings(tmp_path, env={"ALC_RADARR_DELETES": "true",
                                          "ALC_SONARR_DELETES": "false"})
    assert (loaded.radarr_deletes, loaded.sonarr_deletes) == (True, False)
    assert json.loads((tmp_path / "settings.json").read_text())["radarr_deletes"] is False


# -- S2/AUD-002 (#232): a damaged settings file is reported, never rewritten ---


@pytest.mark.parametrize("content,reason", [
    (b"not json{{{", "invalid_json"),
    (b"[1, 2]", "not_an_object"),
])
def test_a_corrupt_settings_file_is_reported_and_the_defaults_apply(tmp_path, caplog, content, reason):
    import logging

    path = tmp_path / "settings.json"
    path.write_bytes(content)
    caplog.set_level(logging.INFO)
    loaded = load_settings(tmp_path, env={})
    assert loaded.dry_run is True and loaded.protected_libraries == ()
    assert loaded.settings_file_unreadable is True
    reported = [record for record in caplog.records
                if record.getMessage() == "settings_file_unreadable"]
    assert reported and reported[0].reason == reason
    assert reported[0].path == str(path)
    # The damaged bytes stay exactly as they are: nothing is rewritten from {}.
    assert path.read_bytes() == content


def test_an_unreadable_settings_file_is_reported_as_an_os_error(tmp_path, caplog, monkeypatch):
    import logging
    from pathlib import Path as PathType

    path = tmp_path / "settings.json"
    path.write_bytes(b'{"grace_days": 21}')
    real_read_text = PathType.read_text

    def refuse(self, *args, **kwargs):
        if self == path:
            raise PermissionError("not readable")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(PathType, "read_text", refuse)
    caplog.set_level(logging.INFO)
    loaded = load_settings(tmp_path, env={})
    assert loaded.settings_file_unreadable is True
    reported = [record for record in caplog.records
                if record.getMessage() == "settings_file_unreadable"]
    assert reported and reported[0].reason == "os_error"
    assert loaded.grace_days == 14


def test_a_settings_file_that_is_not_utf8_is_reported_like_invalid_json(tmp_path, caplog):
    # A file whose bytes are not UTF-8 used to raise an unlogged
    # UnicodeDecodeError at boot, which stopped the app instead of saying what
    # was wrong: it is a damaged file like invalid JSON, and it is kept.
    import logging

    from almali_library_curator.config import SettingsFileUnreadable, update_settings_file

    path = tmp_path / "settings.json"
    original = b"\xff\xfe{"
    path.write_bytes(original)
    caplog.set_level(logging.INFO)

    loaded = load_settings(tmp_path, env={})

    assert loaded.settings_file_unreadable is True
    assert loaded.dry_run is True and loaded.protected_libraries == ()
    reported = [record for record in caplog.records
                if record.getMessage() == "settings_file_unreadable"]
    assert reported and reported[0].reason == "invalid_encoding"
    assert reported[0].path == str(path)
    assert path.read_bytes() == original
    with pytest.raises(SettingsFileUnreadable):
        update_settings_file(tmp_path, {"grace_days": 30})
    assert path.read_bytes() == original


def test_a_readable_settings_file_is_not_flagged(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"grace_days": 21}))

    loaded = load_settings(tmp_path, env={})

    assert loaded.settings_file_unreadable is False


@pytest.mark.parametrize("stored,invalid_key,default", [
    ({"grace_days": "abc"}, "grace_days", 14),
    ({"dry_run": "false"}, "dry_run", True),
    ({"scheduler_enabled": 1}, "scheduler_enabled", True),
    ({"minimum_rating": "high"}, "minimum_rating", 8.0),
    ({"plex_page_size": "200"}, "plex_page_size", 200),
    ({"collection_name": 3}, "collection_name", "Leaving soon"),
    ({"protected_libraries": "Movies"}, "protected_libraries", ()),
    ({"excluded_users": [1, 2]}, "excluded_users", ()),
    ({"thresholds": {"never_watched_months": 0}},
     "thresholds.never_watched_months", 3),
    ({"thresholds": {"stalled_series_months": "six"}},
     "thresholds.stalled_series_months", 6),
    ({"thresholds": [1, 2]}, "thresholds", Thresholds().never_watched_months),
])
def test_an_invalid_stored_value_uses_the_default_and_is_reported(
        tmp_path, caplog, stored, invalid_key, default):
    import logging

    path = tmp_path / "settings.json"
    path.write_text(json.dumps(stored))
    caplog.set_level(logging.INFO)
    loaded = load_settings(tmp_path, env={})
    reported = [record for record in caplog.records
                if record.getMessage() == "settings_value_invalid"]
    assert [getattr(record, "key") for record in reported] == [invalid_key]
    if invalid_key == "thresholds" or invalid_key.startswith("thresholds."):
        # The foundation loader keeps its contract (it drops thresholds); the
        # runtime path the web and the scan read is where they apply.
        from almali_library_curator.scan.settings import load_runtime_settings

        runtime = load_runtime_settings(tmp_path)
        if invalid_key == "thresholds":
            assert runtime.thresholds == Thresholds()
        else:
            assert getattr(runtime.thresholds, invalid_key.split(".", 1)[1]) == default
    else:
        assert getattr(loaded, invalid_key) == default


def test_a_value_the_validators_refuse_is_still_refused(tmp_path):
    # S1e (#47): an unsupported language is refused, like an invalid scan time
    # or rating source, instead of silently rendering the wrong screen. #232
    # keeps that refusal: it mirrors the environment path, which raises too.
    for stored, message in (({"scan_time": "25:00"}, "scan_time"),
                            ({"locale": "fr"}, "locale"),
                            ({"rating_source": "imdb"}, "rating_source")):
        path = tmp_path / "settings.json"
        path.write_text(json.dumps(stored))
        with pytest.raises(ValueError, match=message):
            load_settings(tmp_path, env={})
        assert path.read_text() == json.dumps(stored)


def test_a_valid_settings_file_loads_and_saves_exactly_as_before(tmp_path, caplog):
    import logging
    from dataclasses import replace

    from almali_library_curator.config import save_settings
    from almali_library_curator.scan.settings import load_runtime_settings

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "grace_days": 21, "dry_run": False, "minimum_rating": 9,
        "protected_libraries": ["Movies", "Shows"],
        "thresholds": {"never_watched_months": 9},
    }))
    caplog.set_level(logging.INFO)
    loaded = load_runtime_settings(tmp_path)
    assert loaded.settings_file_unreadable is False
    assert (loaded.grace_days, loaded.dry_run, loaded.minimum_rating) == (21, False, 9.0)
    assert loaded.protected_libraries == ("Movies", "Shows")
    assert loaded.thresholds.never_watched_months == 9
    assert loaded.thresholds.stalled_series_months == 6
    assert not [record for record in caplog.records
                if record.getMessage().startswith("settings_")]

    save_settings(replace(loaded, grace_days=30))

    assert load_runtime_settings(tmp_path) == replace(loaded, grace_days=30)


def test_a_wrong_typed_protection_value_names_the_key_and_keeps_the_default(tmp_path):
    # A protection value of the wrong type falls back to its default, which
    # widens what deletion may touch: the keys are named at runtime so every
    # screen can say so, and the file keeps the value the owner must repair.
    from dataclasses import replace

    from almali_library_curator.config import RUNTIME_FIELDS, save_settings

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "protected_libraries": "Movies",
        "curated_libraries": 3,
        "excluded_users": "Guest",
        "grace_days": "many",
    }))

    loaded = load_settings(tmp_path, env={})

    assert loaded.protected_libraries == ()
    assert loaded.curated_libraries == () and loaded.excluded_users == ()
    assert loaded.grace_days == 14
    assert set(loaded.settings_invalid_keys) == {
        "protected_libraries", "curated_libraries", "excluded_users", "grace_days"}
    assert "settings_invalid_keys" in RUNTIME_FIELDS
    # Never written: the stored value stays until a save replaces it.
    save_settings(replace(loaded, protected_libraries=("Movies",)))
    saved = json.loads(path.read_text())
    assert "settings_invalid_keys" not in saved
    assert load_settings(tmp_path, env={}).settings_invalid_keys == ()


def test_a_save_while_the_settings_file_is_corrupt_is_refused(tmp_path):
    from almali_library_curator.config import (
        SettingsFileUnreadable, save_settings, update_settings_file,
    )

    path = tmp_path / "settings.json"
    original = b"not json{{{"
    path.write_bytes(original)
    with pytest.raises(SettingsFileUnreadable):
        update_settings_file(tmp_path, {"plex_base_url": "http://plex:32400"})
    assert path.read_bytes() == original
    with pytest.raises(SettingsFileUnreadable):
        save_settings(load_settings(tmp_path, env={}))
    assert path.read_bytes() == original
    assert not (tmp_path / "settings.json.bak").exists()


def test_a_successful_save_keeps_the_last_good_copy(tmp_path):
    from almali_library_curator.config import save_settings, update_settings_file

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"grace_days": 21}))
    previous = path.read_bytes()
    update_settings_file(tmp_path, {"grace_days": 30})
    backup = tmp_path / "settings.json.bak"
    assert backup.read_bytes() == previous
    assert backup.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text())["grace_days"] == 30

    save_settings(load_settings(tmp_path, env={}))

    assert json.loads(backup.read_text())["grace_days"] == 30


def test_first_run_creates_the_file_without_a_backup(tmp_path):
    load_settings(tmp_path, env={})
    assert (tmp_path / "settings.json").exists()
    assert not (tmp_path / "settings.json.bak").exists()


def test_the_write_syncs_the_file_and_the_directory(tmp_path, monkeypatch):
    import os
    import stat

    from almali_library_curator.config import save_settings

    loaded = load_settings(tmp_path, env={})
    calls = []
    real_fsync = os.fsync

    def record(fd):
        calls.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", record)
    save_settings(loaded)

    assert False in calls  # the settings file itself
    assert calls[-1] is True  # and the directory that now names it


def test_the_settings_file_goes_through_the_one_atomic_write(tmp_path, monkeypatch):
    """AUD-014: the settings write keeps no copy of the rename dance."""
    from pathlib import Path

    from almali_library_curator import atomic_write
    from almali_library_curator.config import save_settings

    loaded = load_settings(tmp_path, env={})  # the first run writes the file
    written = []
    real_write_bytes = atomic_write.write_bytes

    def record(path, data):
        written.append(Path(path).name)
        real_write_bytes(path, data)

    monkeypatch.setattr(atomic_write, "write_bytes", record)
    save_settings(loaded)

    # The last good copy first, then the file itself, both through the helper.
    assert written == ["settings.json.bak", "settings.json"]
