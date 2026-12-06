"""POST-only owner actions. The lifecycle/protection engines own all SQL writes."""
import json
import logging
import os
from dataclasses import asdict, fields, replace
from pathlib import Path
import re
import tempfile
import threading
import time

from flask import abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from almali_library_curator import library_scope, secret_store
from almali_library_curator.config import (
    PLEX_TOKEN_STORED, RUNTIME_FIELDS, SECRET_FIELDS, SERVICE_KEY_FIELDS, Settings,
    SettingsFileUnreadable, update_settings_file,
)
from almali_library_curator.detection.models import Candidate, Category, Unit
from almali_library_curator.i18n import translate
from almali_library_curator.lifecycle import LifecycleEngine
from almali_library_curator.lifecycle.models import (
    DuplicateMarkError, GraceRangeError, LifecycleError, ProtectedItemError,
    RequestStateError, UncuratedItemError,
)
from almali_library_curator.lifecycle.reverts import ArrReverter
from almali_library_curator.lifecycle.safety import set_kill_switch
from almali_library_curator.plex import PlexClient, auth, identity
from almali_library_curator.plex.client import PlexAuthError, PlexError, PlexUnavailableError
from almali_library_curator.protection import ProtectionEngine
from almali_library_curator.protection.engine import keep_forever_key
from almali_library_curator.protection.models import is_series_unit
from almali_library_curator.radarr import RadarrAuthError, RadarrClient, RadarrError, RadarrUnavailableError
from almali_library_curator.scan.pipeline import build_detection
from almali_library_curator.scan import rows as scan_rows
from almali_library_curator.detection import text
from almali_library_curator.sonarr import SonarrAuthError, SonarrClient, SonarrError, SonarrUnavailableError
from almali_library_curator.tautulli import TautulliAuthError, TautulliClient, TautulliError, TautulliUnavailableError
from almali_library_curator.tmdb import TmdbAuthError, TmdbClient, TmdbError, TmdbUnavailableError
from almali_library_curator.tmdb.client import DEFAULT_BASE_URL as TMDB_DEFAULT_BASE_URL
from almali_library_curator.web.forms import (
    boolean, validate_plex_connection, validate_service_connection, validate_settings,
)
from almali_library_curator.web.models import (
    LEAVING_SORTS, LIBRARY_MAX_PAGE_SIZE, LIBRARY_TABS, LIBRARY_TYPES,
)
from almali_library_curator.web.resources import get_db, get_settings
from almali_library_curator.web.views import (
    EDITABLE_SETTINGS, SERVICE_BRANDS, connections_view, go_live_view, now, plex_form_view, plex_signin_view,
    service_forms_view, settings_view,
)

logger = logging.getLogger(__name__)

# #232: the Settings fields the settings file stores (never a secret, a
# runtime fact or a path the process derives).
_STORED_SETTINGS = frozenset(
    field_.name for field_ in fields(Settings)
) - SECRET_FIELDS - RUNTIME_FIELDS - {'config_dir', 'database_path'}


class InvalidScope(ValueError):
    """The submitted scope does not describe a synced media row."""


class NotCandidate(ValueError):
    """A fresh detection pass no longer matches the submitted scope."""


class StaleVersion(ValueError):
    """#133: the version the page showed is no longer stored as shown, or it
    is the last one left."""


def _version_files(media_item_id, media_id, file_path):
    """#133: the file to remove and the files kept, or ``None`` when stale.

    Read from what the last sync stored: the posted version must still be
    there with that file, and another version with its own file must stay.
    """
    rows = get_db().execute(
        "SELECT mv.plex_media_id, mv.file_path FROM media_versions mv"
        " JOIN media_items mi ON mi.id = mv.media_item_id"
        " WHERE mv.media_item_id = ? AND mi.item_type = 'movie' ORDER BY mv.position",
        (media_item_id,),
    ).fetchall()
    marked = [row for row in rows
              if row["plex_media_id"] == media_id and row["file_path"] == file_path]
    kept = [row["file_path"] for row in rows
            if row["file_path"] and row["plex_media_id"] != media_id
            and row["file_path"] != file_path]
    if len(marked) != 1 or not file_path or not kept:
        return None
    return kept


def _scope(identifier):
    conn = get_db()
    row = conn.execute('SELECT * FROM media_items WHERE id=?', (identifier,)).fetchone()
    if row is None:
        raise InvalidScope()
    try:
        unit = Unit(request.form.get('unit', row['item_type']))
        numbers = tuple(sorted({int(part) for raw in request.form.getlist('seasons')
                                for part in raw.split(',') if part.strip()}))
    except ValueError as error:
        raise InvalidScope() from error
    if unit == Unit.SEASONS:
        known = {r[0] for r in conn.execute('SELECT DISTINCT season_number FROM episodes'
                                           ' WHERE series_rating_key=?', (row['plex_rating_key'],))}
        if row['item_type'] != 'series' or not numbers or not set(numbers) <= known:
            raise InvalidScope()
    elif numbers or unit.value != row['item_type']:
        raise InvalidScope()
    return Candidate(identifier, row['plex_rating_key'], row['title'], unit, numbers, (),
                     row['file_size_bytes'] or 0, row['rating'], {})


def _fresh_candidate(scope):
    # Detection for this one item: the full scan's answer for it, current
    # to the database, without a scan of the whole library (#6).
    settings = get_settings()
    # S2 (#155): the TMDB answers of this one-item pass are fetched on the
    # request thread, so they make one bounded attempt. A failure leaves the
    # rating as the cache or Plex has it, exactly as before.
    tmdb = (TmdbClient.from_settings(settings, **_request_path_options(settings))
            if settings.tmdb_api_token else None)
    detection = build_detection(get_db(), settings, now, tmdb=tmdb)
    outcome = detection.scan_items([scope.media_item_id])
    rows = [*outcome.candidates, *(row.candidate for row in outcome.protected)]
    for row in rows:
        if (row.media_item_id, row.unit, row.seasons) == (scope.media_item_id, scope.unit, scope.seasons):
            return row
    raise NotCandidate()


# S1 (#144): a Mark or an Undo runs on a request thread, so its collection
# writes make one bounded attempt and never queue long behind another one.
# A write that still fails leaves the durable request for the retry the scan
# already runs, exactly as before; "Marked" is never claimed for it.
PLEX_COLLECTION_TIMEOUT_SECONDS = 5.0


def _request_path_options(settings):
    """One bounded attempt for a call a web request waits on (#155 S2).

    The scans and the deletion executor build their clients with the
    defaults, so their retries are untouched.
    """
    return {"timeout": PLEX_COLLECTION_TIMEOUT_SECONDS, "max_retries": 0, "backoff_seconds": 0}


def _collection_client(settings):
    """The Plex collection port of a web request: one bounded attempt (S1).

    A hung Plex costs the request a short call per write instead of a retry
    ladder of about a minute, and the process-wide collection lock is never
    waited on past that same bound. The scans and the deletion executor build
    their own client from the settings, so their retries are untouched.
    """
    if not (settings.plex_base_url and settings.plex_token):
        return None
    timeout = min(settings.plex_timeout_seconds, PLEX_COLLECTION_TIMEOUT_SECONDS)
    return PlexClient.from_settings(
        settings, timeout=timeout, max_retries=0, backoff_seconds=0,
        collection_lock_timeout=timeout,
    )


def _engine():
    settings = get_settings()
    plex = _collection_client(settings)
    # The same arr clients a removal uses, so a cancellation can undo the
    # side effects a failed removal left applied (#69). Without a
    # configured arr there is nothing to talk to, and a cancel that still
    # holds applied effects is refused instead of claiming a revert.
    # S2 (#155): a revert runs on the request thread, so it makes one
    # bounded attempt per call; a failure refuses the cancellation exactly as
    # before, and nothing is claimed as reverted.
    fast = _request_path_options(settings)
    radarr = RadarrClient.from_settings(settings, **fast) if settings.radarr_base_url else None
    sonarr = SonarrClient.from_settings(settings, **fast) if settings.sonarr_base_url else None
    # S1 (#155): an Undo cleans up its own request only; the backlog of
    # earlier failed cleanups stays with the retry the scan already runs.
    return LifecycleEngine(get_db(), settings=settings, clock=now, collections=plex,
                           protection=ProtectionEngine(get_db(), settings=settings),
                           reverter=ArrReverter(radarr=radarr, sonarr=sonarr),
                           cleanup_backlog_on_cancel=False)


# #63: the row anchor is an HTML id this app wrote, and the view values are
# the ones the Library screen itself understands. Nothing a request posts is
# echoed unchecked into the redirect: a tampered value is dropped, the action
# still happens.
ROW_ANCHOR_PATTERN = re.compile(r'[a-z][a-z0-9-]{0,63}')
ROW_CATEGORIES = frozenset(member.value for member in Category)
# #134: the orders a Library list can be in, so a posted one is accepted only
# when the screen itself could have offered it.
ROW_SORTS = frozenset(LEAVING_SORTS)
# #176: the types a Library list can be filtered to; All is the default and
# never travels.
ROW_TYPES = frozenset(LIBRARY_TYPES) - {'all'}
# #183: the shape of a Plex library key a row action may carry back.
ROW_LIBRARY_PATTERN = re.compile(r'[A-Za-z0-9_-]{1,64}')
# The paging a row action carries back: the page the screen was on, bounded so
# no posted number becomes an unbounded offset.
ROW_MAX_PAGE = 10_000


def _bounded_number(value, maximum):
    """A posted positive number, or None when it is not one (#63)."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= maximum else None


def _keep(media_item_id, *, kept):
    """Keep forever (or undo it), then move the rows between the lists (#195).

    The owner wants a kept row in Protected at once, not at the next scan, and
    an undone keep back in Candidates. AUD-009: what moves is what the
    protection engine says the keep covers — every unit of a kept series —
    and the flash names the whole series when it is one. Returns the flash
    key of the action.
    """
    conn, settings = get_db(), get_settings()
    scope = _scope(media_item_id)
    engine = ProtectionEngine(conn, settings=settings)
    if kept:
        engine.keep_forever(scope)
    else:
        engine.undo_keep_forever(scope)
    part = text.reason_part(keep_forever_key(scope.unit))
    scan_rows.move_kept_row(
        conn, scope.media_item_id, scope.unit.value, scope.seasons,
        kept=engine.keep_forever_for(scope) is not None,
        reason=translate(part['key'], settings.locale), reason_parts=(part,))
    if kept:
        return ('web.flash.keep_forever_series' if is_series_unit(scope.unit)
                else 'web.flash.keep_forever')
    return ('web.flash.keep_forever_undone_series' if is_series_unit(scope.unit)
            else 'web.flash.keep_forever_undone')


def _posted_view():
    """The Library view and row a posted row action came from (#63).

    Returns the query arguments that rebuild the view the owner pressed the
    action on, and the anchor of the row, or empty values when the action was
    posted without them.
    """
    params = {}
    tab = request.form.get('tab', '')
    if tab in LIBRARY_TABS:
        params['tab'] = tab
    category = request.form.get('category', '')
    if category in ROW_CATEGORIES:
        params['category'] = category
    sort = request.form.get('sort', '')
    if sort in ROW_SORTS:
        params['sort'] = sort
    type_ = request.form.get('type', '')
    if type_ in ROW_TYPES:
        params['type'] = type_
    # #183: a library key the screen could have offered; anything else is
    # dropped and the list shows every library.
    library = request.form.get('library', '')
    if ROW_LIBRARY_PATTERN.fullmatch(library):
        params['library'] = library
    # #177: a reversed sort travels as reverse=1, and nothing else does.
    if request.form.get('reverse', '') == '1':
        params['reverse'] = 1
    page = _bounded_number(request.form.get('page'), ROW_MAX_PAGE)
    if page is not None:
        params['page'] = page
    per_page = _bounded_number(request.form.get('per_page'), LIBRARY_MAX_PAGE_SIZE)
    if per_page is not None:
        params['per_page'] = per_page
    anchor = request.form.get('anchor', '')
    return params, anchor if ROW_ANCHOR_PATTERN.fullmatch(anchor) else ''


def _result(key, endpoint='web.library', *, category=None, flash_params=None, **params):
    # Keys stay in the session; the shell translates at rendering time.
    # A message with a placeholder is translated here, in the reader's
    # language, because the shell translates a flash key without parameters.
    message = key
    if flash_params:
        message = translate(key, g.get('locale', get_settings().locale)).format(**flash_params)
    # #197: a Library row action sent in the background by row-actions.js
    # answers with its outcome instead of a redirect: the page moves the row
    # itself, so nothing is flashed for a later page.
    if endpoint == 'web.library' and request.headers.get('X-Requested-With') == 'fetch':
        locale = g.get('locale', get_settings().locale)
        return jsonify(ok=category != 'error',
                       message=message if flash_params else translate(key, locale))
    if category is None:
        flash(message)
    else:
        flash(message, category)
    # #63: a row action posts the Library view it was pressed on back, so the
    # redirect rebuilds that view and the row instead of the top of the screen.
    view, anchor = _posted_view() if endpoint == 'web.library' else ({}, '')
    location = url_for(endpoint, lang=g.get('locale', get_settings().locale),
                       **{**view, **params})
    if anchor:
        location = f'{location}#{anchor}'
    return redirect(location, code=303)


def _perform(action, success, endpoint='web.library', *, flash_params=None, **params):
    """Run one posted action; ``success`` is the flash key once it works.

    ``success`` may be a callable, so an action whose message depends on
    what it did (a keep on a series names the whole series) answers its own
    key.
    """
    try:
        action()
    except DuplicateMarkError:
        key = 'web.flash.duplicate_mark'
    except ProtectedItemError:
        key = 'web.flash.protected'
    except GraceRangeError:
        key = 'web.flash.grace_range'
    except RequestStateError:
        key = 'web.flash.request_state'
    except InvalidScope:
        key = 'web.flash.invalid_scope'
    except NotCandidate:
        key = 'web.flash.not_candidate'
    except StaleVersion:
        key = 'web.flash.version_stale'
    except UncuratedItemError:
        key = 'web.flash.not_curated'
    except SettingsFileUnreadable:
        # #232: the file exists but cannot be read. The save refuses and the
        # damaged bytes stay; the banner on every screen explains the rest.
        key = 'web.flash.settings_file_unreadable'
    except Exception as error:
        # A collection write may fail AFTER the durable engine transition.
        # Do not claim success, roll it back, or expose an external error body.
        get_db().rollback()
        logger.warning('web_action_failed', extra={'error_type': type(error).__name__})
        key = 'web.flash.action_failed'
    else:
        key = success() if callable(success) else success
        return _result(key, endpoint, category='success', flash_params=flash_params, **params)
    return _result(key, endpoint, category='error', flash_params=flash_params, **params)


# One attempt, bounded: the owner is waiting on the form (and on the worker).
PLEX_TEST_TIMEOUT_SECONDS = 10.0
# Where each Plex form posts back to: the wizard's Plex step or Connections.
PLEX_ORIGINS = {'setup': ('web.setup', {'step': 'plex'}), 'connections': ('web.connections', {})}


def _plex_origin():
    return 'setup' if request.form.get('origin') == 'setup' else 'connections'


def _redirect_origin(origin):
    endpoint, params = PLEX_ORIGINS[origin]
    return redirect(url_for(endpoint, lang=g.get('locale', get_settings().locale), **params), code=303)


def _confirmation_page(title_key, message_key, confirm_key, action_url, cancel_url, *, fields=None,
                       danger=False, params=None):
    """Render an explicit, CSRF-protected confirmation without mutating state.

    ``danger`` marks the confirming step as the one that arms a deletion (#64).
    ``params`` fill the safe placeholders of the title and the message (the
    brand of the service a key belongs to, #147).
    """
    return render_template('web/confirm_action.html', title_key=title_key, message_key=message_key,
                           confirm_key=confirm_key, action_url=action_url, cancel_url=cancel_url,
                           fields=fields or {}, danger=danger, params=params or {})


def _plex_page(origin, status, *, errors=None, base_url=None, servers=()):
    """Re-render the page the Plex form came from; nothing has been stored."""
    from almali_library_curator.web.routes import WIZARD_STEPS
    conn, current = get_db(), get_settings()
    signin = plex_signin_view(read_signin_state(current.config_dir), servers=servers)
    plex = plex_form_view(current, errors=errors, base_url=base_url, signin=signin)
    # S7: the card the refused save came from is the card rendered open, with
    # its message, so the owner never has to look for it.
    services = connections_view(conn, current, probe=False, open_service='plex')
    forms = service_forms_view(current)
    if origin == 'setup':
        return render_template('web/setup.html', step='plex', steps=WIZARD_STEPS, connections=services,
                               model=settings_view(conn, current), tested=False, plex=plex,
                               service_forms=forms), status
    return render_template('web/connections.html', model=services, tested=False, plex=plex,
                           service_forms=forms), status


def _test_plex(settings, address, token):
    """None when Plex answers with a server identity, else the error key (S12 rule 3)."""
    client = PlexClient(address, token,
                        timeout=min(settings.plex_timeout_seconds, PLEX_TEST_TIMEOUT_SECONDS),
                        rate_limit_per_second=0, max_retries=0, backoff_seconds=0,
                        config_dir=settings.config_dir)
    try:
        client.server_identity()
        return None
    except PlexAuthError:
        outcome = 'token_refused'
    except PlexUnavailableError:
        outcome = 'unreachable'
    except PlexError:
        outcome = 'not_a_server'
    except Exception as error:
        logger.warning('plex_connection_test_error', extra={'error_type': type(error).__name__})
        outcome = 'not_a_server'
    logger.info('plex_connection_test_failed', extra={'outcome': outcome})
    return 'web.form.plex_' + outcome


# -- the optional service keys (S20) ------------------------------------------
#
# One key per optional service, entered in the app, tested against the
# service and stored encrypted in the same Fernet store as the Plex token.

# One attempt, bounded: the owner is waiting on the form (S20 rule 3).
SERVICE_TEST_TIMEOUT_SECONDS = 10.0
# Where each service form posts back to: the wizard's connections step or
# Connections.
SERVICE_ORIGINS = {'setup': ('web.setup', {'step': 'connections'}),
                   'connections': ('web.connections', {})}
# The client of every service, with the errors it raises: the key was
# refused, the service could not be reached, or it answered something else.
SERVICE_CLIENTS = {
    'sonarr': (SonarrClient, SonarrAuthError, SonarrUnavailableError, SonarrError),
    'radarr': (RadarrClient, RadarrAuthError, RadarrUnavailableError, RadarrError),
    'tautulli': (TautulliClient, TautulliAuthError, TautulliUnavailableError, TautulliError),
    'tmdb': (TmdbClient, TmdbAuthError, TmdbUnavailableError, TmdbError),
}


def _service_origin():
    return 'setup' if request.form.get('origin') == 'setup' else 'connections'


def _services_page(origin, status, *, errors=None, service=None, base_url=None):
    """Re-render the page the service form came from; nothing has been stored."""
    from almali_library_curator.web.routes import WIZARD_STEPS
    conn, current = get_db(), get_settings()
    forms = service_forms_view(current, errors=errors, service=service, base_url=base_url)
    if origin == 'setup':
        return render_template('web/setup.html', step='connections', steps=WIZARD_STEPS,
                               connections=connections_view(conn, current, probe=False,
                                                            open_service=service),
                               model=settings_view(conn, current), tested=False,
                               plex=plex_form_view(current), service_forms=forms), status
    return render_template('web/connections.html',
                           model=connections_view(conn, current, probe=False,
                                                  open_service=service),
                           tested=False, plex=plex_form_view(current), service_forms=forms), status


def _test_service(service, address, key):
    """None when the service answers with its own API, else the error key.

    One attempt, bounded: the owner is waiting on the form (S20 rule 3).
    """
    client_class, auth_error, unavailable_error, other_error = SERVICE_CLIENTS[service]
    client = client_class(address, key, timeout=SERVICE_TEST_TIMEOUT_SECONDS,
                          rate_limit_per_second=0, max_retries=0, backoff_seconds=0)
    try:
        if service == 'tautulli':
            client.users()
        elif service == 'tmdb':
            client.movie(550)
        else:
            client.system_status()
        return None
    except auth_error:
        outcome = 'key_refused'
    except unavailable_error:
        outcome = 'unreachable'
    except other_error:
        outcome = 'not_service'
    except Exception as error:
        logger.warning('service_connection_test_error',
                       extra={'service': service, 'error_type': type(error).__name__})
        outcome = 'not_service'
    logger.info('service_connection_test_failed', extra={'service': service, 'outcome': outcome})
    return 'web.form.service_' + outcome


# -- the Plex sign-in state (S13) ----------------------------------------------
#
# The pending sign-in lives in ``<config_dir>/plex-signin.json`` (owner-only,
# atomically replaced) so every Gunicorn worker can render it. It holds the
# PIN id, the code and translation keys only: the code is not a credential
# and the auth token never reaches this file, a page or a log line.

SIGNIN_FILE_NAME = 'plex-signin.json'
# Poll every two seconds for at most fifteen minutes: the PIN's own
# lifetime (S13 rule 1).
SIGNIN_POLL_INTERVAL_SECONDS = 2.0
SIGNIN_POLL_ATTEMPTS = 450


def read_signin_state(config_dir):
    """The stored sign-in state, or None. Never raises and never holds a token."""
    try:
        payload = json.loads((Path(config_dir) / SIGNIN_FILE_NAME).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def clear_signin_state(config_dir) -> None:
    (Path(config_dir) / SIGNIN_FILE_NAME).unlink(missing_ok=True)


def take_signin_state(config_dir):
    """Read the state; a terminal one is cleared so its message shows once."""
    state = read_signin_state(config_dir)
    if state and state.get('state') in ('succeeded', 'failed', 'cancelled'):
        clear_signin_state(config_dir)
    return state


def _write_signin_state(config_dir, state) -> None:
    path = Path(config_dir) / SIGNIN_FILE_NAME
    data = (json.dumps(state, indent=2, sort_keys=True) + '\n').encode('utf-8')
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f'.{SIGNIN_FILE_NAME}.')
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _finish_signin(config_dir, state, message=None) -> None:
    current = read_signin_state(config_dir) or {}
    merged = {key: current.get(key) for key in ('version', 'pin_id', 'code', 'client_identifier')}
    merged['state'] = state
    merged['message'] = message
    _write_signin_state(config_dir, merged)


def _poll_signin(config_dir, settings, plex_tv_base_url, interval, attempts):
    """Poll plex.tv until the token arrives, then store exactly like T9a.

    Runs in the background thread of the request that started the sign-in,
    outside any request context: everything it needs was captured then. A
    cancel wins over an arrived token -- the state is re-read before
    anything is stored -- and every failure is explicit and stores nothing
    (S13 rules 1, 4 and 5).
    """
    try:
        token = None
        for _ in range(attempts):
            state = read_signin_state(config_dir)
            if state is None or state.get('state') != 'pending':
                return  # cancelled or replaced: store nothing
            try:
                token = auth.poll_pin(
                    state['pin_id'], base_url=plex_tv_base_url,
                    client_identifier=(state.get('client_identifier')
                                       or identity.client_identifier(config_dir)))
            except auth.PlexPinExpiredError:
                _finish_signin(config_dir, 'failed', 'web.form.plex_signin_expired')
                return
            except auth.PlexTvRefusedError:
                _finish_signin(config_dir, 'failed', 'web.form.plex_signin_refused')
                return
            except auth.PlexTvError:
                _finish_signin(config_dir, 'failed', 'web.form.plex_signin_unreachable')
                return
            if token:
                break
            time.sleep(interval)
        else:
            # Fifteen minutes of polling is the PIN's own lifetime.
            _finish_signin(config_dir, 'failed', 'web.form.plex_signin_expired')
            return
        state = read_signin_state(config_dir)
        if state is None or state.get('state') != 'pending':
            return  # cancelled while the last poll was in flight
        address = settings.plex_base_url
        if address:
            # Test the arrived token against the configured server with the
            # existing client, then store exactly like the manual flow.
            failure = _test_plex(settings, address, token)
            if failure:
                _finish_signin(config_dir, 'failed', failure)
                return
            secret_store.store_plex_token(config_dir, token)
            update_settings_file(config_dir, {'plex_base_url': address})
            _finish_signin(config_dir, 'succeeded', 'connections.plex.signin.succeeded')
            logger.info('plex_signin_completed', extra={'address_saved': True})
        else:
            # No address yet: the token is stored encrypted now, and the
            # owner picks the address among their own servers (S13 rule 3).
            # The app never writes an address the owner did not pick.
            secret_store.store_plex_token(config_dir, token)
            _finish_signin(config_dir, 'authorized')
            logger.info('plex_signin_completed', extra={'address_saved': False})
    except Exception as error:
        logger.warning('plex_signin_failed', extra={'error_type': type(error).__name__})
        _finish_signin(config_dir, 'failed', 'web.form.plex_signin_unreachable')


def register_plex_actions(bp):
    @bp.post('/connections/plex')
    def save_plex():
        origin, current = _plex_origin(), get_settings()
        if current.plex_env_managed:
            # The page shows the environment note in place of the form.
            return _plex_page(origin, 409)
        stored = current.plex_token if current.plex_token_status == PLEX_TOKEN_STORED else ''
        address, token, changed, errors = validate_plex_connection(
            request.form, stored_token=stored, stored_address=current.plex_base_url)
        if errors:
            submitted = (request.form.get('plex_base_url') or '').strip()
            # Never echo user info (a credential) typed into the address.
            return _plex_page(origin, 400, errors=errors, base_url='' if '@' in submitted else submitted)
        failure = _test_plex(current, address, token)
        if failure:
            return _plex_page(origin, 400, errors={'plex': failure}, base_url=address)

        def action():
            if changed:
                secret_store.store_plex_token(current.config_dir, token)
            update_settings_file(current.config_dir, {'plex_base_url': address})
            # A completed manual save (or a picked address) ends any pending
            # sign-in: the manual form stays usable at all times (S13 rule 5).
            clear_signin_state(current.config_dir)
            logger.info('plex_connection_saved', extra={'plex_credential_replaced': changed})

        endpoint, params = PLEX_ORIGINS[origin]
        return _perform(action, 'web.flash.plex_saved', endpoint, **params)

    @bp.post('/connections/plex/signin')
    def start_plex_signin():
        """Start the PIN flow: create the PIN and poll in the background."""
        origin, current = _plex_origin(), get_settings()
        if current.plex_env_managed:
            return _plex_page(origin, 409)
        state = read_signin_state(current.config_dir)
        if state and state.get('state') in ('pending', 'authorized'):
            endpoint, params = PLEX_ORIGINS[origin]
            return _result('web.flash.plex_signin_pending', endpoint, **params)
        # S1 (#145): the PIN is created with the installation's own client
        # identifier, the same one every Plex client of this install sends.
        identifier = identity.client_identifier(current.config_dir)
        try:
            pin = auth.create_pin(base_url=auth.PLEX_TV_BASE_URL,
                                  client_identifier=identifier)
        except auth.PlexTvRefusedError:
            return _plex_page(origin, 400, errors={'signin': 'web.form.plex_signin_refused'})
        except auth.PlexTvError:
            return _plex_page(origin, 400, errors={'signin': 'web.form.plex_signin_unreachable'})
        _write_signin_state(current.config_dir, {
            'version': 1,
            'pin_id': pin.id,
            'code': pin.code,
            'client_identifier': identifier,
            'state': 'pending',
            'message': None,
        })
        threading.Thread(
            target=_poll_signin,
            args=(current.config_dir, current, auth.PLEX_TV_BASE_URL,
                  SIGNIN_POLL_INTERVAL_SECONDS, SIGNIN_POLL_ATTEMPTS),
            daemon=True,
            name='plex-signin-poll',
        ).start()
        logger.info('plex_signin_started')
        return _redirect_origin(origin)

    @bp.post('/connections/plex/signin/cancel')
    def cancel_plex_signin():
        """Cancel the pending sign-in. The poll thread stores nothing (S13
        rule 4), and a token already stored on arrival is forgotten, so the
        whole sign-in is undone."""
        origin, current = _plex_origin(), get_settings()
        state = read_signin_state(current.config_dir)
        if state and state.get('state') in ('pending', 'authorized'):
            if state.get('state') == 'authorized':
                secret_store.forget_plex_token(current.config_dir)
            _finish_signin(current.config_dir, 'cancelled')
            logger.info('plex_signin_cancelled')
        return _redirect_origin(origin)

    @bp.post('/connections/plex/signin/servers')
    def plex_signin_servers():
        """Offer the owner's own servers from plex.tv (S13 rule 3)."""
        origin, current = _plex_origin(), get_settings()
        if current.plex_env_managed:
            return _plex_page(origin, 409)
        state = read_signin_state(current.config_dir)
        if not state or state.get('state') != 'authorized':
            return _redirect_origin(origin)
        if current.plex_token_status != PLEX_TOKEN_STORED or not current.plex_token:
            # The stored token was forgotten meanwhile; start again.
            return _plex_page(origin, 400, errors={'signin': 'web.form.plex_signin_expired'})
        try:
            servers = auth.list_resources(
                current.plex_token, base_url=auth.PLEX_TV_BASE_URL,
                client_identifier=identity.client_identifier(current.config_dir))
        except auth.PlexTvError:
            logger.info('plex_resources_failed')
            return _plex_page(origin, 400, errors={'signin': 'web.form.plex_resources_unreachable'})
        return _plex_page(origin, 200, servers=servers)

    @bp.get('/connections/plex/signin/status')
    def plex_signin_status():
        """The state of the waiting sign-in, without consuming it (#16).

        The waiting panel polls this and rewrites its status line only: the
        page is never reloaded, so a manual address or token the owner is
        typing is never lost. A terminal state is not consumed here; it is
        shown once, on the page the owner reloads.
        """
        current = get_settings()
        locale = g.get('locale', current.locale)
        state = read_signin_state(current.config_dir) or {}
        signin = state.get('state')
        message, icon = '', 'clock'
        if signin == 'pending':
            message = translate('connections.plex.signin.waiting', locale)
        elif signin == 'authorized':
            message = translate('connections.plex.signin.authorized', locale)
            icon = 'check'
        elif signin == 'succeeded':
            message = translate(state.get('message') or 'connections.plex.signin.succeeded', locale)
            icon = 'check'
        elif signin == 'failed':
            message = translate(state.get('message') or 'web.form.plex_signin_unreachable', locale)
            icon = 'warning'
        elif signin == 'cancelled':
            message = translate('connections.plex.signin.cancelled', locale)
            icon = 'power'
        return jsonify({'state': signin or '', 'message': message, 'icon': icon,
                        'pending': signin == 'pending'})

    @bp.post('/connections/plex/forget')
    def forget_plex():
        origin, current = _plex_origin(), get_settings()
        if current.plex_env_managed:
            return _plex_page(origin, 409)
        endpoint, params = PLEX_ORIGINS[origin]
        return _confirmation_page(
            'confirm.forget_plex.title', 'confirm.forget_plex.message', 'connections.plex.forget',
            url_for('web.confirm_forget_plex', lang=g.get('locale', current.locale)),
            url_for(endpoint, lang=g.get('locale', current.locale), **params), fields={'origin': origin})

    @bp.post('/connections/plex/forget/confirm')
    def confirm_forget_plex():
        origin, current = _plex_origin(), get_settings()
        if current.plex_env_managed:
            return _plex_page(origin, 409)

        def action():
            secret_store.forget_plex_token(current.config_dir)
            # Without a token an authorized sign-in cannot continue either.
            clear_signin_state(current.config_dir)
            logger.info('plex_token_forgotten')

        endpoint, params = PLEX_ORIGINS[origin]
        return _perform(action, 'web.flash.plex_forgotten', endpoint, **params)


def register_service_actions(bp):
    """The optional service keys, entered in the app (S20).

    One key per service, tested against the service before it is stored and
    kept encrypted in the same Fernet store as the Plex token. The key never
    reaches a page, a flash message or a log line (S20 rules 3 to 7).
    """

    @bp.post('/connections/<service>')
    def save_service(service):
        if service not in SERVICE_KEY_FIELDS:
            abort(404)
        origin, current = _service_origin(), get_settings()
        if service in current.env_managed_services:
            # The page shows the environment note in place of the form.
            return _services_page(origin, 409, service=service)
        key_field = SERVICE_KEY_FIELDS[service]
        # Only a key that came from the encrypted store can be kept; an
        # unreadable entry reads as no key at all (S20 rule 9).
        stored = getattr(current, key_field) if key_field in current.stored_secrets else ''
        address, key, changed, errors = validate_service_connection(
            request.form, service, stored_key=stored,
            stored_address=getattr(current, service + '_base_url'))
        if errors:
            submitted = (request.form.get(service + '_base_url') or '').strip()
            # Never echo user info, query/fragment secrets or any rejected address.
            unsafe = (service + '_base_url') in errors or any(c in submitted for c in '@?#')
            return _services_page(origin, 400, errors=errors, service=service,
                                  base_url='' if unsafe else submitted)
        if service == 'tmdb':
            # TMDB asks for no address: its own default stays (S20 rule 1).
            address = current.tmdb_base_url or TMDB_DEFAULT_BASE_URL
        failure = _test_service(service, address, key)
        if failure:
            return _services_page(origin, 400, errors={'service': failure}, service=service,
                                  base_url=address)

        def action():
            with secret_store.writer_lock(current.config_dir):
                # Pair the key and address atomically so concurrent saves never
                # mix them and a failed settings write rolls the store back.
                state = secret_store.read_secret(current.config_dir, key_field)
                if not changed and (state.status != secret_store.STORED or state.token != key):
                    raise RuntimeError('stored service key changed during the connection test')
                need_store = changed
                prior = secret_store.snapshot_store(current.config_dir) if need_store else None
                if need_store:
                    secret_store.store_secret(current.config_dir, key_field, key)
                try:
                    if service != 'tmdb':
                        update_settings_file(current.config_dir, {service + '_base_url': address})
                except BaseException:
                    if need_store:
                        secret_store.restore_store(current.config_dir, prior)
                    raise
            logger.info('service_connection_saved',
                        extra={'service': service, 'service_key_replaced': changed})

        endpoint, params = SERVICE_ORIGINS[origin]
        return _perform(action, 'web.flash.service_saved', endpoint,
                        flash_params={'service': SERVICE_BRANDS[service]}, **params)

    @bp.post('/connections/<service>/forget')
    def forget_service(service):
        if service not in SERVICE_KEY_FIELDS:
            abort(404)
        origin, current = _service_origin(), get_settings()
        if service in current.env_managed_services:
            return _services_page(origin, 409, service=service)
        # S5 (#147): forgetting a key asks first, exactly like forgetting the
        # Plex token. Only the confirmed POST deletes anything.
        endpoint, params = SERVICE_ORIGINS[origin]
        return _confirmation_page(
            'confirm.forget_service.title', 'confirm.forget_service.message',
            'connections.service.forget',
            url_for('web.confirm_forget_service', service=service,
                    lang=g.get('locale', current.locale)),
            url_for(endpoint, lang=g.get('locale', current.locale), **params),
            fields={'origin': origin}, params={'service': SERVICE_BRANDS[service]})

    @bp.post('/connections/<service>/forget/confirm')
    def confirm_forget_service(service):
        if service not in SERVICE_KEY_FIELDS:
            abort(404)
        origin, current = _service_origin(), get_settings()
        if service in current.env_managed_services:
            return _services_page(origin, 409, service=service)

        def action():
            secret_store.forget_secret(current.config_dir, SERVICE_KEY_FIELDS[service])
            logger.info('service_key_forgotten', extra={'service': service})

        endpoint, params = SERVICE_ORIGINS[origin]
        return _perform(action, 'web.flash.service_forgotten', endpoint,
                        flash_params={'service': SERVICE_BRANDS[service]}, **params)


def register_actions(bp):
    register_plex_actions(bp)
    register_service_actions(bp)

    @bp.post('/items/<int:media_item_id>/mark')
    def mark(media_item_id):
        def action():
            scope = _scope(media_item_id)
            # S14 rule 6: nothing outside the curated scope may be marked.
            # Checked before the fresh detection pass so the owner sees the
            # scope refusal, not the generic no-longer-a-candidate one.
            if not library_scope.item_is_curated(get_db(), get_settings(), media_item_id):
                raise UncuratedItemError('outside the curated scope')
            candidate = _fresh_candidate(scope)
            days = request.form.get('grace_days')
            try:
                days = int(days) if days not in (None, '') else None
            except ValueError as error:
                raise GraceRangeError() from error
            _engine().mark_for_removal(candidate, grace_days=days, marked_by='owner')
        return _perform(action, 'web.flash.marked')

    @bp.post('/items/<int:media_item_id>/versions/<int:media_id>/remove')
    def remove_version(media_item_id, media_id):
        """#133: ask first, naming the file removed and the files kept."""
        locale = g.get('locale', get_settings().locale)
        file_path = request.form.get('file_path', '')
        kept = _version_files(media_item_id, media_id, file_path)
        if kept is None:
            return _result('web.flash.version_stale', 'web.duplicates', category='error')
        row = get_db().execute("SELECT title FROM media_items WHERE id = ?",
                               (media_item_id,)).fetchone()
        return _confirmation_page(
            'confirm.remove_version.title', 'confirm.remove_version.message',
            'action.remove_version',
            url_for('web.confirm_remove_version', media_item_id=media_item_id,
                    media_id=media_id, lang=locale),
            url_for('web.duplicates', lang=locale),
            fields={'file_path': file_path}, danger=True,
            params={'title': row['title'] if row else '', 'file': file_path,
                    'kept': ', '.join(kept)})

    @bp.post('/items/<int:media_item_id>/versions/<int:media_id>/remove/confirm')
    def confirm_remove_version(media_item_id, media_id):
        """#133: mark the version; the grace period and final check follow."""
        def action():
            file_path = request.form.get('file_path', '')
            if _version_files(media_item_id, media_id, file_path) is None:
                raise StaleVersion()
            try:
                _engine().mark_version_for_removal(
                    media_item_id, media_id, file_path, marked_by='owner')
            except LifecycleError as error:
                if type(error) is LifecycleError:
                    raise StaleVersion() from error
                raise
        return _perform(action, 'web.flash.version_marked', 'web.duplicates')

    def cancel(request_id, keep):
        def action():
            engine = _engine()
            try:
                removal = engine._request_by_id(request_id)
            except Exception as error:
                raise RequestStateError() from error
            (engine.keep_it if keep else engine.undo)(removal)
        return _perform(action, 'web.flash.kept' if keep else 'web.flash.undone')

    @bp.post('/requests/<int:request_id>/undo')
    def undo(request_id):
        return cancel(request_id, False)

    @bp.post('/requests/<int:request_id>/keep')
    def keep(request_id):
        return cancel(request_id, True)

    @bp.post('/items/<int:media_item_id>/keep-forever')
    def keep_forever(media_item_id):
        outcome = {}

        def action():
            outcome['success'] = _keep(media_item_id, kept=True)
        return _perform(action, lambda: outcome['success'])

    @bp.post('/items/<int:media_item_id>/undo-keep-forever')
    def undo_keep_forever(media_item_id):
        outcome = {}

        def action():
            outcome['success'] = _keep(media_item_id, kept=False)
        return _perform(action, lambda: outcome['success'])

    @bp.post('/actions/scan')
    def run_scan():
        try:
            accepted = current_app.extensions['scan_runner'].start_background()
        except Exception as error:
            logger.warning('web_scan_start_failed', extra={'error_type': type(error).__name__})
            return _result('web.flash.action_failed', category='error')
        return _result('web.flash.scan_started' if accepted else 'web.flash.scan_running')

    def _validated_settings():
        """The submitted settings, or the refused page; the form is never trusted."""
        # The synced library list decides the S14 rule 7 refusal.
        conn, current = get_db(), get_settings()
        libraries = tuple((row['plex_key'], row['title'])
                          for row in conn.execute('SELECT plex_key, title FROM libraries'))
        settings, errors = validate_settings(current, request.form, libraries=libraries)
        if errors:
            return None, render_template('web/settings.html', model=settings_view(
                conn, current, errors=errors), submitted=request.form, danger=None), 400
        # #231: an ALC_* variable wins over the form, so a posted value for a
        # setting it manages changes nothing, not even the go-live guard.
        managed = {name: getattr(current, name) for name in current.env_managed_fields}
        return replace(settings, **managed), None, None

    def _store_settings(settings, current):
        """#231: write the settings the form edits, except those the
        environment manages, so no ALC_* value is ever written back."""
        changes = {name: getattr(settings, name) for name in EDITABLE_SETTINGS
                   if name not in current.env_managed_fields}
        # #232: a stored key of the wrong type runs on its default, and the
        # banner promises that saving repairs it, so its default is stored
        # too, even when the form does not edit it (still never an ALC_* value).
        changes.update({name: getattr(settings, name) for name in current.settings_invalid_keys
                        if name in _STORED_SETTINGS and name not in current.env_managed_fields
                        and name not in changes})
        changes['thresholds'] = asdict(settings.thresholds)
        return update_settings_file(settings.config_dir, changes)

    def _go_live_response(settings, current):
        """The confirmation panel when this save would arm the deletions (#64).

        One guard, evaluated before any save path can store the settings, so
        no form field and no early return can turn dry run off without the
        panel the owner confirms.
        """
        if not (current.dry_run and settings.dry_run is False):
            return None
        return render_template('web/settings.html', model=settings_view(get_db(), current),
                               submitted=request.form, danger=go_live_view(get_db(), current)), 200

    @bp.post('/settings')
    def save():
        settings, refused, status = _validated_settings()
        if refused is not None:
            return refused, status
        current, wizard = get_settings(), request.form.get('wizard_step')
        if wizard == 'libraries':
            # The first-run wizard's library step edits the libraries only: its
            # form carries no dry-run control, so a dry run posted with it is
            # not the owner's intent. The stored value stays, and the deletions
            # can only be armed on Settings, through the panel below (#64).
            settings = replace(settings, dry_run=current.dry_run)
        guard = _go_live_response(settings, current)
        if guard is not None:
            return guard
        if wizard == 'libraries':
            # The first-run wizard continues with its next step.
            return _perform(lambda: _store_settings(settings, current), 'web.flash.settings_saved',
                            'web.setup', step='connections')
        return _perform(lambda: _store_settings(settings, current), 'web.flash.settings_saved',
                        'web.settings')

    @bp.post('/settings/dry-run/confirm')
    def confirm_dry_run():
        """#64: store the settings the go-live panel summarised and confirmed.

        The form is the owner's to edit until they submit it: turning dry run
        back on here saves it with the ordinary message, never with the one
        that says the deletions are live.
        """
        settings, refused, status = _validated_settings()
        if refused is not None:
            return refused, status
        current = get_settings()
        flashed = 'web.flash.settings_saved' if settings.dry_run else 'web.flash.dry_run_off'
        return _perform(lambda: _store_settings(settings, current), flashed, 'web.settings')

    @bp.post('/settings/kill-switch')
    def kill_switch():
        try:
            enabled = boolean(request.form.get('enabled'))
        except ValueError:
            return _result('web.flash.invalid_scope', 'web.settings', category='error')
        if not enabled:
            return _confirmation_page(
                'confirm.resume_deletions.title', 'confirm.resume_deletions.message',
                'action.resume_deletions',
                url_for('web.confirm_resume_deletions', lang=g.get('locale', get_settings().locale)),
                url_for('web.settings', lang=g.get('locale', get_settings().locale)), danger=True)
        return _perform(lambda: set_kill_switch(get_db(), True), 'web.flash.kill_switch_on', 'web.settings')

    @bp.post('/settings/kill-switch/confirm')
    def confirm_resume_deletions():
        return _perform(lambda: set_kill_switch(get_db(), False),
                        'web.flash.kill_switch_off', 'web.settings')
