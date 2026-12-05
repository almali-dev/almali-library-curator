"""Presentation-neutral, credential-free screen contracts."""
from dataclasses import dataclass, field

from almali_library_curator.plex.posters import is_poster_thumb
from almali_library_curator.scan.rows import DEFAULT_SORT, DEFAULT_TYPE, SORTS, TYPES


@dataclass(frozen=True)
class ItemView:
    media_item_id: int
    unit: str
    seasons: tuple[int, ...]
    title: str
    type_badge: str
    categories: tuple[str, ...]
    reasons: tuple[str, ...]
    reason: str
    size_bytes: int
    disk: str | None
    rating: float | None
    rating_source: str | None
    protection_kind: str | None = None
    protection_reason: str | None = None
    # #47: the reasons as a key plus raw parameters, rendered in the request's
    # language; the text fields above stay for rows written before them.
    reason_parts: tuple[dict, ...] = ()
    protection_reason_parts: tuple[dict, ...] = ()
    # #48: the last activity measured with the row, carried by the cache.
    last_played_at: str | None = None
    # #128: what the scope holds, read from the synced episode rows: the
    # whole series' seasons and episodes, or a seasons row's episodes.
    season_count: int | None = None
    episode_count: int | None = None
    # #139: the poster the sync stored for the row's item (a seasons row
    # carries its series' poster). The raw value never reaches the page: the
    # card asks ``has_poster`` and the app serves the image.
    thumb: str | None = None
    # #153: the item's IMDb address, built when the scan published the row:
    # the id's title page, or a search for the item's own title and year.
    # ``None`` means the card shows no link.
    imdb_url: str | None = None
    # #162: the scores Plex sent, and the Rotten Tomatoes search address.
    imdb_rating: float | None = None
    tmdb_rating: float | None = None
    tmdb_url: str | None = None
    # #182: the owner kept this exact scope forever since the scan published
    # the row; it moves to Protected at the next scan.
    kept_forever: bool = False
    # #183: the title of the Plex library the item belongs to.
    library_title: str | None = None
    # #193: the item's year, shown after its title.
    year: int | None = None

    @property
    def has_poster(self) -> bool:
        """True when the stored thumb may become a poster request (S3)."""
        return is_poster_thumb(self.thumb)


# The three tabs of the Library screen. One request shows one of them, and
# every row action posts the tab it was pressed on back (#63).
LIBRARY_TABS = ('candidates', 'leaving_soon', 'protected')

# The Library and Protected tabs show this many rows at a time, and never
# more, however large a page the request asks for (#48).
LIBRARY_PAGE_SIZE = 50
LIBRARY_MAX_PAGE_SIZE = 100

# #134: the orders a list can be asked for. Candidates and Protected share
# them; Leaving soon keeps its own current order (the soonest deletion date)
# and adds the same four.
LIBRARY_SORTS = SORTS
LEAVING_DEFAULT_SORT = 'due'
LEAVING_SORTS = (LEAVING_DEFAULT_SORT,) + SORTS

# #176: the types every Library list can be filtered to.
LIBRARY_TYPES = TYPES


@dataclass(frozen=True)
class ItemsView:
    items: tuple[ItemView, ...]
    category_counts: dict[str, int]
    would: bool
    last_scan: dict | None
    # #48: one page of the rows, with the total the page is part of.
    page: int = 1
    page_size: int = LIBRARY_PAGE_SIZE
    pages: int = 1
    total: int = 0
    has_next: bool = False
    has_previous: bool = False
    # #134: the order the rows were read in, default when none was asked.
    sort: str = DEFAULT_SORT
    # #176: the type the rows were filtered to, and the count of every type.
    type: str = DEFAULT_TYPE
    type_counts: dict[str, int] = field(default_factory=dict)
    # #177: True when the owner reversed the sort.
    reverse: bool = False
    # #183: the Plex library the rows were filtered to (its key, or 'all'),
    # and the count of every library.
    library: str = 'all'
    library_counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class LeavingItem:
    id: int
    media_item_id: int
    title: str
    unit: str | None
    seasons: tuple[int, ...]
    size_bytes: int
    disk: str | None
    state: str
    days_left: int | None
    grace_days: int | None
    progress: float | None
    recheck_status: str | None
    cancel_reason: str | None
    error: str | None
    unreadable: bool = False
    # #64: when the files go, and how many files that is. The date is already
    # rendered in the reader's language; the count is the scope's own files.
    due_label: str | None = None
    file_count: int = 0
    # #136: the parameters of the stored failure key, so a refusal names the
    # other library in the reader's language instead of baking text in.
    error_params: dict[str, str] = field(default_factory=dict)
    # #134: the facts the sort orders of the Leaving soon list read, from the
    # media item the request belongs to. None means unknown, never zero.
    added_at: str | None = None
    rating: float | None = None
    last_played_at: str | None = None
    # #139: the poster of the item the request belongs to, from media_items.
    thumb: str | None = None
    # #153: the item's IMDb address, built from the live item (a seasons
    # request links to its series, never to "1923 S1").
    imdb_url: str | None = None
    # #162: the scores Plex sent, and the Rotten Tomatoes search address.
    imdb_rating: float | None = None
    tmdb_rating: float | None = None
    tmdb_url: str | None = None
    # #183: the Plex library of the item the request belongs to.
    library_title: str | None = None
    # #193: the item's year, shown after its title.
    year: int | None = None
    library_key: str | None = None

    @property
    def has_poster(self) -> bool:
        """True when the stored thumb may become a poster request (S3)."""
        return is_poster_thumb(self.thumb)
    # #206: the type badge and the scope line every other card shows. The
    # counts are None for a movie or a version, which has no scope line.
    kind: str | None = None
    season_count: int | None = None
    episode_count: int | None = None


@dataclass(frozen=True)
class GoLiveView:
    """What turning dry run off puts at risk (#64): what is now due.

    Read once, before the setting is stored, so the confirmation lists the
    items, the space and the first date the deletions would run.
    """

    items: int
    size_bytes: int
    first_due: str | None
    kill_switch: bool


@dataclass(frozen=True)
class LeavingView:
    items: tuple[LeavingItem, ...]
    cancelled: tuple[LeavingItem, ...]
    # #134: the order the open items were read in (its own current order by
    # default: the soonest deletion date first).
    sort: str = LEAVING_DEFAULT_SORT
    # #176: the type the open items were filtered to, and the count of every
    # type among the open items.
    type: str = DEFAULT_TYPE
    type_counts: dict[str, int] = field(default_factory=dict)
    # #177: True when the owner reversed the sort.
    reverse: bool = False
    # #183: the Plex library the open items were filtered to (its key, or
    # 'all'), and the count of every library among the open items.
    library: str = 'all'
    library_counts: dict[str, int] = field(default_factory=dict)
    # #210: the page of the open items the Leaving soon tab shows, with the
    # same pager fields as Candidates; ``total`` counts every open item of
    # the chosen type and library, on every page.
    page: int = 1
    pages: int = 1
    per_page: int = 50
    total: int = 0
    has_next: bool = False
    has_previous: bool = False


@dataclass(frozen=True)
class Totals:
    size_bytes: int
    count: int


@dataclass(frozen=True)
class SummaryView:
    candidates: Totals
    leaving_soon: Totals
    protected: Totals
    grace_days: int
    protection_sources: tuple[str, ...]
    freed_bytes: int
    deleted_count: int
    first_month: str | None
    last_scan: dict | None


# The History page shows the newest events in pages of this many rows.
HISTORY_PAGE_SIZE = 50


@dataclass(frozen=True)
class EventView:
    id: int
    outcome: str
    title: str
    unit: str
    category: str | None
    reason: str | None
    size_bytes: int | None
    freed_bytes: int | None
    disk: str | None
    marked_by: str | None
    occurred_at: str
    error: str | None
    # #136: the parameters of the stored failure key, rendered per screen.
    # Not a published CSV column, so the export keeps its contract.
    error_params: dict[str, str] = field(default_factory=dict)
    # #141: the event's item and the poster the sync stored for it, so the
    # card shows the same poster as the Library (#139). Neither is a CSV
    # column; an event whose item is gone keeps no id and shows the
    # placeholder.
    media_item_id: int | None = None
    thumb: str | None = None
    # #153: the item's IMDb address; an event whose item is gone searches the
    # title it stored, and an event with no title either shows no link.
    imdb_url: str | None = None
    # #162: the scores Plex sent, and the Rotten Tomatoes search address.
    imdb_rating: float | None = None
    tmdb_rating: float | None = None
    tmdb_url: str | None = None

    @property
    def has_poster(self) -> bool:
        """True when the stored thumb may become a poster request (S3)."""
        return self.media_item_id is not None and is_poster_thumb(self.thumb)


@dataclass(frozen=True)
class HistoryView:
    events: tuple[EventView, ...]
    freed_per_month: dict[str, int]
    outcome: str | None
    month: str | None
    # The History page shows the newest events in pages (issue #9).
    page: int = 1
    page_size: int = HISTORY_PAGE_SIZE
    has_next: bool = False
    has_previous: bool = False
    pages: int = 1


@dataclass(frozen=True)
class SourcesView:
    plex_users: int
    tautulli_since: str | None
    disk_count: int


@dataclass(frozen=True)
class ServiceView:
    """One service of the Connections screen (S7).

    The screen is one card per service, so the card carries what it needs to
    say: its state, the one line of what the service adds (the same copy the
    first-run checklist uses), whether it is the required connection, and
    whether the server renders it open. ``brand_key`` names a service that
    has no proper name of its own (the host paths); ``facts`` are the
    display-ready values of a card that has no form to carry them.
    """
    name: str
    status: str
    adds_key: str = ''
    brand_key: str | None = None
    required: bool = False
    open: bool = False
    facts: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ConnectionsView:
    services: tuple[ServiceView, ...]
    sources: SourcesView


@dataclass(frozen=True)
class ServiceFormView:
    """One optional service's key form (S20).

    Only a masked key ever reaches it, and only when the key really comes
    from the encrypted store. The address field is None for TMDB, which
    asks for no address (S20 rule 1).
    """
    name: str
    brand: str
    url_field: str | None
    key_field: str
    base_url: str
    key_mask: str | None
    env_managed: bool
    key_unreadable: bool
    errors: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PlexServerOptionView:
    """One of the owner's own servers offered as the address (S13 rule 3)."""
    name: str
    address: str


@dataclass(frozen=True)
class PlexSignInView:
    """The state of a Plex sign-in. The code is not a credential and may
    be shown; a token never reaches this view (S13 rules 1 and 5)."""
    state: str  # pending | authorized | succeeded | failed | cancelled
    code: str | None = None
    link: str | None = None
    message: str | None = None  # a translation key, not text
    servers: tuple[PlexServerOptionView, ...] = ()


@dataclass(frozen=True)
class PlexFormView:
    """The Plex connection form. Only a masked token ever reaches it (S12)."""
    base_url: str
    token_mask: str | None
    env_managed: bool
    token_unreadable: bool
    errors: dict[str, str] = field(default_factory=dict)
    signin: PlexSignInView | None = None


@dataclass(frozen=True)
class SettingsView:
    values: dict
    kill_switch: bool
    libraries: tuple[dict, ...]
    users: tuple[dict, ...]
    errors: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SetupOptionView:
    """One optional connection of the first-run checklist (S3 rule 4).

    ``name`` is the service and survives a translation; ``brand`` is its own
    name (a proper name, the same in every language) or None for the host
    paths, which ``brand_key`` names instead.
    """
    name: str
    brand: str | None
    brand_key: str | None
    state: str  # configured | not_configured
    value_key: str


@dataclass(frozen=True)
class SetupStepView:
    """One numbered step of the first-run checklist (S3).

    ``state`` is what the step says about itself: done, pending, running,
    failed or optional (an optional step still open). ``action`` is a
    symbolic name the template turns into the screen it leads to; the view
    builds no URL, so it stays usable without a request. ``item_state`` is an
    existing ``state.*`` badge for the steps that show a mode (dry run or
    real deletion) instead of a progress state.
    """
    number: int
    title_key: str
    state: str
    required: bool
    value_key: str | None = None
    value_params: dict = field(default_factory=dict)
    note_key: str | None = None
    note_params: dict = field(default_factory=dict)
    action: str | None = None
    action_key: str | None = None
    options: tuple[SetupOptionView, ...] = ()
    item_state: str | None = None
    # The card this step's action opens (``/connections?service=<name>``), so
    # the owner lands on the connection the step just named (S7).
    action_service: str | None = None
    # The first step still open: where the checklist says to start.
    active: bool = False


@dataclass(frozen=True)
class SetupChecklistView:
    """The whole first-run checklist and whether it belongs on screen.

    S3: it is shown while a required step is open (Plex not configured, or
    no finished analysis) and disappears once both are done; the optional
    steps never keep it on screen.
    """
    steps: tuple[SetupStepView, ...]
    done: int
    total: int
    remaining_key: str | None
    visible: bool


@dataclass(frozen=True)
class AboutLink:
    """One project link of the About page: a translation key and its address."""
    label_key: str
    url: str


@dataclass(frozen=True)
class AboutView:
    """The About page facts (S19 rule 1): the running version and the links.

    No database row, no service and no secret reaches this view.
    """
    version: str
    links: tuple[AboutLink, ...]


@dataclass(frozen=True)
class ScanStepView:
    """One step of the last recorded scan run and how it ended."""
    name: str  # sync | enrichment | detection | recheck | deletion
    status: str  # finished | failed | skipped | pending


@dataclass(frozen=True)
class ScanStatusView:
    """The outcome of the last scan run, as the owner reads it (S2).

    ``state`` is what happened overall: never, running, finished, failed or
    skipped. The steps carry the run's own record; a raw exception body or a
    bare class name never reaches the view.
    """
    state: str
    steps: tuple[ScanStepView, ...] = ()
    finished_at: str | None = None


# The Duplicates screen shows at most this many groups of each list, and
# says so when it cuts one (#132).
DUPLICATES_GROUP_LIMIT = 100


@dataclass(frozen=True)
class DuplicateCopy:
    """One copy of a duplicate: the library holding it, and one of its versions.

    ``resolution``, ``video_codec`` and ``bitrate_kbps`` are the facts Plex
    sent for this version; a fact the server omitted is ``None`` and the
    screen shows it as unknown, never as zero (#132). ``markers`` names what
    keeps the copy safe: ``protected_library`` or ``keep_forever``.
    """

    media_item_id: int
    library: str | None
    resolution: str | None
    video_codec: str | None
    size_bytes: int | None
    bitrate_kbps: int | None
    markers: tuple[str, ...] = ()
    # #133: the version's identity, and whether it is the one the app
    # suggests keeping (the highest resolution).
    plex_media_id: int | None = None
    file_path: str | None = None
    suggested_keep: bool = False


@dataclass(frozen=True)
class DuplicateGroup:
    """One duplicated title, with every copy or every version of it."""

    title: str
    item_type: str
    copies: tuple[DuplicateCopy, ...]
    # The space the whole group takes, summed from the copies; a group whose
    # sizes Plex never sent measures 0 for the order only, and its copies
    # still show unknown.
    size_bytes: int = 0
    # #139: the poster of the group, from the live media_items row of its
    # first copy, so the card shows one image beside the title.
    media_item_id: int = 0
    thumb: str | None = None
    # #153: one IMDb address for the group, from its first copy's item.
    imdb_url: str | None = None
    # #162: the scores Plex sent, and the Rotten Tomatoes search address.
    imdb_rating: float | None = None
    tmdb_rating: float | None = None
    tmdb_url: str | None = None

    @property
    def has_poster(self) -> bool:
        """True when the stored thumb may become a poster request (S3)."""
        return is_poster_thumb(self.thumb)


@dataclass(frozen=True)
class DuplicatesView:
    """The read-only Duplicates screen (#132).

    Two lists, each read-only: the same title in more than one curated
    library, and one item holding more than one version. Nothing here marks,
    deletes or adds to any freed-space figure; deleting a version is #133.
    """

    same_title: tuple[DuplicateGroup, ...] = ()
    versions: tuple[DuplicateGroup, ...] = ()
    limit: int = DUPLICATES_GROUP_LIMIT
    truncated: bool = False

    @property
    def empty(self) -> bool:
        return not self.same_title and not self.versions


@dataclass(frozen=True)
class LibraryView:
    summary: SummaryView
    candidates: ItemsView
    protected: ItemsView
    leaving_soon: LeavingView
    sources: SourcesView
    tab: str
    # S15 rule 5: unit type -> the configured arr whose deletions are off.
    warnings: dict = field(default_factory=dict)
    # Current settings, not the last scan's mode: they tell owners whether a
    # final re-check can lead to a deletion on every Library tab.
    dry_run: bool = False
    kill_switch: bool = False
