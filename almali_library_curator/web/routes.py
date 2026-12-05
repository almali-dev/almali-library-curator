"""Screen routes and CSV export over the typed view models."""
import csv
from datetime import datetime
import io
import logging

from flask import Blueprint, Response, g, jsonify, render_template, request, stream_with_context, url_for

from almali_library_curator.detection import text
from almali_library_curator.i18n import translate
from almali_library_curator.scan import last_scan
from almali_library_curator.scan import rows as scan_rows
from almali_library_curator.web import actions as web_actions
from almali_library_curator.web import format as fmt
from almali_library_curator.web import posters as web_posters
from almali_library_curator.web.models import (
    DEFAULT_SORT, LEAVING_DEFAULT_SORT, LEAVING_SORTS, LIBRARY_PAGE_SIZE,
    LIBRARY_SORTS, LIBRARY_TABS, LIBRARY_TYPES,
)
from almali_library_curator.web.resources import get_db, get_settings
from almali_library_curator.web.views import (
    CONNECTION_SERVICES, EVENT_COLUMNS,
    about_view, connections_view, duplicates_view, history_rows, history_view, library_view,
    plex_configured, plex_form_view, plex_signin_view, scan_status_view, service_forms_view,
    setup_checklist_view, settings_view, sources_view,
)

bp = Blueprint('web', __name__, template_folder='templates')

logger = logging.getLogger(__name__)

WIZARD_STEPS = ('plex', 'libraries', 'connections')


def _locale():
    return g.get('locale', get_settings().locale)


@bp.app_template_filter('size')
def _size_filter(value):
    return fmt.human_size(value, _locale())


@bp.app_template_filter('month')
def _month_filter(value):
    return fmt.month_label(value, _locale())


@bp.app_template_filter('date')
def _date_filter(value):
    """An ISO instant as a localised date; an unparsable value stays as it is."""
    try:
        moment = datetime.fromisoformat(value or '')
    except (TypeError, ValueError):
        return value or ''
    return text.day_month_year(_locale(), moment)


@bp.app_template_global('reason_text')
def _reason_text(parts, fallback):
    """A stored reason in the request's language, or its stored text (S1d).

    Rows written before reasons carried parts have only the text, and a part
    this version cannot render falls back to it too, so an old snapshot or a
    newer key never leaves the row without a reason.
    """
    if not parts:
        return fallback
    try:
        return text.render_reason(_locale(), parts)
    except (KeyError, TypeError, ValueError):
        logger.warning('reason_parts_unreadable')
        return fallback


# Sections that answer a GET: the language switch lands on the section root
# when the page it is on came from a POST (a form re-render or a confirmation),
# so the switch never GETs a POST-only URL and answers 405 (S1, #73).
GET_SECTIONS = frozenset({'about', 'history', 'connections', 'settings', 'setup'})


@bp.app_template_global('locale_switch_path')
def _locale_switch_path():
    """The page the language switch may GET: this one, or its GET section."""
    section = request.path.strip('/').split('/')[0]
    if request.method == 'GET' and not g.get('error_page'):
        return request.path
    return '/' + section if section in GET_SECTIONS else '/'


def _invalid_keys_text(keys):
    """#232: the stored keys whose default is in use, named in this language.

    The sentence lives in the catalogs and the keys are data, so the template
    carries no copy.
    """
    if not keys:
        return ''
    return translate('settings.invalid_keys', _locale()).replace('{keys}', ', '.join(keys))


@bp.context_processor
def _shell():
    # Error pages use the bare app layout: a refused request (CSRF) must not
    # load settings or open the database, and a 500 must render without them.
    if g.get('error_page'):
        return {}
    settings = get_settings()
    conn = get_db()
    local_now = datetime.now().astimezone()
    return {
        'sources': sources_view(conn, settings),
        'configured': {name: bool(getattr(settings, name + '_base_url') and getattr(settings, key))
                       for name, key in (('sonarr', 'sonarr_api_key'), ('radarr', 'radarr_api_key'))},
        'unraid': bool(settings.unraid_root),
        # Local wall-clock time, as the owner reads the schedule ("today 06:00").
        'last_scan_label': fmt.scan_label(last_scan(conn), _locale(), local_now),
        # S4: the analysis that is still to come, next to the last one.
        'next_scan_label': fmt.next_scan_label(settings.scan_time, _locale(), local_now),
        'dry_run': settings.dry_run,
        # #232: a settings file that cannot be read is the defaults in use.
        'settings_file_unreadable': settings.settings_file_unreadable,
        # #232: which stored values fell back to their default, and the
        # sentence that names them. Both are runtime facts, never written.
        'settings_invalid_keys': settings.settings_invalid_keys,
        'settings_invalid_keys_text': _invalid_keys_text(settings.settings_invalid_keys),
        # The daily time the schedule promises, in the same local clock.
        'scan_time': settings.scan_time,
        'plural': fmt.plural,
    }


def _scope_key(media_item_id, unit, seasons):
    return (media_item_id, unit, tuple(sorted(seasons)))


# #207: the only query keys a pager link carries. Copying the whole query
# would hand url_for its own control keys (_scheme, _external, _anchor,
# _method, endpoint) from any link the owner opens.
LIBRARY_PAGER_KEYS = ('tab', 'category', 'sort', 'type', 'library', 'reverse', 'per_page', 'lang')


@bp.app_template_global('library_page_url')
def _library_page_url(number):
    """A pager link that keeps the tab, the filter, the sort and the language."""
    args = {key: request.args[key] for key in LIBRARY_PAGER_KEYS if key in request.args}
    args['page'] = number
    return url_for('web.library', **args)


@bp.app_template_global('sort_args')
def _sort_args(sort, sorts):
    """The sort query of a link to a list that supports it (#134).

    No sort is asked for when the request made no valid choice, so the link
    lands on the list's own current order instead of carrying a value the
    list would only ignore.
    """
    return {'sort': sort} if sort in sorts else {}


@bp.app_template_global('type_args')
def _type_args(type_):
    """The type query of a Library link (#176): none for All or an unknown one."""
    return {'type': type_} if type_ in LIBRARY_TYPES and type_ != 'all' else {}


@bp.app_template_global('library_args')
def _library_args(library):
    """The library query of a Library link (#183): none for All."""
    return {'library': library} if library and library != 'all' else {}


@bp.app_template_global('reverse_args')
def _reverse_args(reverse):
    """The direction query of a Library link (#177): only a reversed sort."""
    return {'reverse': 1} if reverse else {}


@bp.app_template_global('query_args')
def _query_args(*parts):
    """The query parts of one link merged, for a single ``**`` in a call."""
    merged = {}
    for part in parts:
        merged.update(part)
    return merged


@bp.app_template_global('row_anchor')
def _row_anchor(kind, identifier, unit=None, seasons=()):
    """The id of one rendered row (#63): where its action returns to.

    A series can carry one row per season run, so the anchor names the unit
    and the seasons too: two rows of one item never share an id.
    """
    parts = [str(kind), str(identifier)]
    if unit:
        parts.append(str(unit))
    parts.extend(str(number) for number in sorted(seasons))
    return '-'.join(parts)


@bp.app_template_global('row_view_fields')
def _row_view_fields(tab, category='all', items=None, sort=None, type_=None, reverse=None,
                     library=None):
    """The hidden fields a row action posts back (#63).

    The tab, the category filter, the sort (#134) and its direction (#177),
    the type (#176) and, past
    the first page,
    the page and the page size the owner asked for: the redirect then
    rebuilds this exact view instead of sending them to Candidates/All at
    the top. Only the values that differ from the screen's defaults travel.
    """
    if sort is None:
        sort = getattr(items, 'sort', '') or ''
    fields = {'tab': tab}
    if tab == 'candidates' and category and category != 'all':
        fields['category'] = category
    default_sort = LEAVING_DEFAULT_SORT if tab == 'leaving_soon' else DEFAULT_SORT
    if sort and sort != default_sort:
        fields['sort'] = sort
    if type_ is None:
        type_ = getattr(items, 'type', None)
    fields.update(_type_args(type_))
    if reverse is None:
        reverse = getattr(items, 'reverse', False)
    fields.update(_reverse_args(reverse))
    if library is None:
        library = getattr(items, 'library', None)
    fields.update(_library_args(library))
    if items is not None and items.page != 1:
        fields['page'] = items.page
    if items is not None and items.page_size != LIBRARY_PAGE_SIZE:
        fields['per_page'] = items.page_size
    return fields


@bp.get('/')
def library():
    tab = request.args.get('tab', 'candidates')
    tab = tab if tab in LIBRARY_TABS else 'candidates'
    category = request.args.get('category') or 'all'
    # #134: the order the owner asked for; an unknown or missing one falls
    # back to each list's own default without an error.
    sort = request.args.get('sort') or None
    # #176: the type the owner asked for; an unknown one shows every type.
    type_ = request.args.get('type') or 'all'
    type_ = type_ if type_ in LIBRARY_TYPES else 'all'
    # #177: only reverse=1 reverses the sort; any other value keeps it.
    reverse = request.args.get('reverse') == '1'
    # #183: the curated library the owner asked for, by its Plex key; an
    # unknown one shows every library.
    libraries = scan_rows.libraries(get_db(), get_settings())
    library = request.args.get('library') or 'all'
    library = library if library in {key for key, _title in libraries} else 'all'
    model = library_view(get_db(), get_settings(), tab=tab, category=category,
                         sort=sort, type_=type_, reverse=reverse, library=library,
                         locale=_locale(),
                         page=request.args.get('page', default=1, type=int),
                         per_page=request.args.get('per_page', default=LIBRARY_PAGE_SIZE,
                                                   type=int))
    # S2: the outcome of the last scan run is visible on the main screen.
    scan = scan_status_view(get_db(), get_settings().config_dir)
    # S3: the first-run checklist, while a required step is still open.
    checklist = setup_checklist_view(get_db(), get_settings(), locale=_locale(), scan=scan,
                                     last_scan_run=model.summary.last_scan)
    # Which candidate scopes already have an open removal (Mark -> Undo).
    open_requests = {_scope_key(item.media_item_id, item.unit, item.seasons): item.id
                     for item in model.leaving_soon.items if not item.unreadable}
    return render_template('web/library.html', model=model, category=category,
                           sort=sort, candidate_sorts=LIBRARY_SORTS,
                           type_filter=type_, library_types=LIBRARY_TYPES, reverse=reverse,
                           library_filter=library, libraries=libraries,
                           leaving_sorts=LEAVING_SORTS, open_requests=open_requests,
                           scope_key=_scope_key, scan=scan, checklist=checklist)


@bp.get('/scan/status')
def scan_status():
    """S2 (#147): whether the analysis is running, for the page to follow it.

    The running status box polls this and reloads the page once when the
    answer leaves the running state, so the outcome the box promises really
    appears. It answers status words only: never a step, a report, a path or
    a credential. It sits behind the owner login like every other screen.
    """
    status = scan_status_view(get_db(), get_settings().config_dir)
    return jsonify({'state': status.state, 'running': status.state == 'running'})


@bp.get('/about')
def about():
    # S19 rule 1: behind the owner login, like every other screen (S17 rule 3).
    return render_template('web/about.html', model=about_view())


@bp.get('/history')
def history():
    model = history_view(get_db(), outcome=request.args.get('outcome') or None,
                         month=request.args.get('month') or None,
                         page=request.args.get('page', default=1, type=int),
                         locale=_locale())
    return render_template('web/history.html', model=model)


@bp.get('/duplicates')
def duplicates():
    # #132: the read-only Duplicates screen. It marks nothing, deletes nothing
    # and changes no freed-space figure; deleting a version is #133.
    return render_template('web/duplicates.html',
                           model=duplicates_view(get_db(), get_settings()))


@bp.get('/connections')
def connections():
    probe = request.args.get('test') == '1'
    current = get_settings()
    signin = plex_signin_view(web_actions.take_signin_state(current.config_dir))
    # S7: the card the owner asked for is the card the server renders open; a
    # sign-in in progress keeps Plex open so its code is on screen.
    open_service = request.args.get('service')
    if open_service not in CONNECTION_SERVICES:
        open_service = None
    if signin is not None and open_service is None:
        open_service = 'plex'
    now = datetime.now().astimezone()
    return render_template('web/connections.html',
                           model=connections_view(get_db(), current, probe=probe,
                                                  open_service=open_service),
                           tested=probe,
                           tested_at=fmt.clock_label(_locale(), now, now) if probe else None,
                           plex=plex_form_view(current, signin=signin),
                           service_forms=service_forms_view(current))


@bp.get('/settings')
def settings():
    # #64: the go-live panel only appears on the answer that asks to confirm.
    return render_template('web/settings.html', model=settings_view(get_db(), get_settings()),
                           danger=None)


@bp.get('/setup')
def setup():
    step = request.args.get('step', WIZARD_STEPS[0])
    step = step if step in WIZARD_STEPS else WIZARD_STEPS[0]
    conn, current = get_db(), get_settings()
    probe = step != 'libraries' and request.args.get('test') == '1'
    # The sign-in outcome is consumed where it is shown: the Plex step.
    signin = plex_signin_view(web_actions.take_signin_state(current.config_dir)) \
        if step == 'plex' else None
    return render_template('web/setup.html', step=step, steps=WIZARD_STEPS,
                           connections=connections_view(
                               conn, current, probe=probe,
                               # The Plex step is about the one required card.
                               open_service='plex' if step == 'plex' else None),
                           model=settings_view(conn, current), tested=probe,
                           plex=plex_form_view(current, signin=signin),
                           service_forms=service_forms_view(current),
                           plex_ready=plex_configured(current),
                           scan=scan_status_view(conn, current.config_dir))


def _csv_cell(value):
    # Spreadsheet formulas are executable content, even when CSV-quoted.
    if isinstance(value, str) and (
        value.startswith(('\t', '\r')) or value.lstrip().startswith(('=', '+', '-', '@'))
    ):
        return "'" + value
    return value


@bp.get('/poster/<int:media_item_id>')
def poster(media_item_id):
    """S2-S5 (#139): the item's poster, served by the app, never Plex's URL."""
    return web_posters.poster_response(media_item_id)


@bp.get('/history.csv')
def history_csv():
    locale = _locale()
    names = list(EVENT_COLUMNS)
    # Only the header row is localised: the columns and the cells keep their
    # published names and escaping, so a spreadsheet still reads the export.
    # The English catalog keeps the field names as the source of that contract.
    header = {name: translate(f'csv.event.{name}', locale) for name in names}

    def rows():
        """The export is streamed, so a long history never fills the memory."""
        buffer = io.StringIO(newline='')
        writer = csv.DictWriter(buffer, fieldnames=names)
        writer.writerow(header)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
        for row in history_rows(get_db(), outcome=request.args.get('outcome') or None,
                                month=request.args.get('month') or None, locale=locale):
            writer.writerow({key: _csv_cell(value) for key, value in dict(row).items()})
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)

    return Response(stream_with_context(rows()), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="history.csv"'})


from almali_library_curator.web.actions import register_actions  # noqa: E402
register_actions(bp)
