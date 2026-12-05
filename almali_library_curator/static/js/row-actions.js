/* Move a Library row without reloading the page (#197).
 *
 * Owner: "Està bé anar a la seguent, però no recarregant tot". A row action
 * form that names the list its row goes to (data-moves-to) is sent in the
 * background with X-Requested-With: fetch; the server answers its outcome as
 * JSON instead of a redirect. On success the row leaves the list, the counts
 * follow, the outcome shows in the flash region and is spoken, and the focus
 * moves to the nearest row that can be acted on. On an error the row stays,
 * the error shows and the focus returns to the pressed button.
 *
 * #201: only rows of the same list are neighbours (a cancelled row is not),
 * and a row without buttons is skipped for the focus. #202: the outcome
 * survives the reload that draws an empty list, it is spoken from one
 * persistent region, the pressed button says it is working, and the form is
 * posted the ordinary way only when the request never reached the server; any
 * other unexpected answer reloads the page with a generic error instead of
 * sending the action twice. #203: every count on the page is refreshed from
 * the server's own page. #205: while a row action runs, the page says so
 * (data-row-action-busy), so a finished scan waits before it reloads.
 */
(function () {
  'use strict';

  if (!window.fetch || !window.FormData || !Element.prototype.closest) {
    return;
  }

  var STORED_OUTCOME = 'alc-row-outcome';
  var reduceMotion = window.matchMedia &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var polite = document.querySelector('[data-row-announcer="polite"]');
  var busyCount = 0;

  function text(name) {
    return (polite && polite.getAttribute(name)) || '';
  }

  function withTitle(title, message) {
    var format = text('data-outcome-format');
    if (!title || format.indexOf('{message}') === -1) {
      return message;
    }
    return format.replace('{title}', title).replace('{message}', message);
  }

  function announce(message) {
    var region = polite;
    if (!region) {
      return;
    }
    // Emptied first and filled a moment later, so the change is announced
    // even when the same words are said twice, and after the focus moved.
    region.textContent = '';
    window.setTimeout(function () { region.textContent = message; }, 100);
  }

  function showOutcome(kind, message) {
    var template = document.querySelector('template[data-flash-template="' + kind + '"]');
    var main = document.querySelector('main');
    if (template && main) {
      var region = main.querySelector('.flash-region');
      if (!region) {
        region = document.createElement('div');
        region.className = 'flash-region';
        main.insertBefore(region, main.firstChild);
      }
      region.innerHTML = '';
      var notice = template.content.firstElementChild.cloneNode(true);
      // A success is spoken by the persistent polite region, so its notice is
      // only seen; an error notice keeps its role="alert" and speaks itself.
      if (kind !== 'error') {
        notice.removeAttribute('role');
      }
      notice.querySelector('span').textContent = message;
      notice.querySelector('[data-dismiss-flash]').addEventListener('click', function () {
        if (notice.parentNode) {
          notice.parentNode.removeChild(notice);
        }
      });
      region.appendChild(notice);
    }
    if (kind !== 'error') {
      announce(message);
    }
  }

  function reloadWith(kind, message) {
    try {
      window.sessionStorage.setItem(STORED_OUTCOME, JSON.stringify({kind: kind, message: message}));
    } catch (error) {
      // No storage: the reload still shows the current state.
    }
    window.location.reload();
  }

  function showStoredOutcome() {
    var stored = null;
    try {
      stored = window.sessionStorage.getItem(STORED_OUTCOME);
      window.sessionStorage.removeItem(STORED_OUTCOME);
    } catch (error) {
      return;
    }
    if (!stored) {
      return;
    }
    try {
      stored = JSON.parse(stored);
    } catch (error) {
      return;
    }
    if (stored && stored.message) {
      showOutcome(stored.kind === 'error' ? 'error' : 'success', stored.message);
    }
  }

  function changeCount(link, delta) {
    var count = link && link.querySelector('.count');
    if (!count) {
      return;
    }
    var match = count.textContent.match(/(\d+)/);
    if (match) {
      var value = Math.max(0, parseInt(match[1], 10) + delta);
      count.textContent = count.textContent.replace(match[1], String(value));
    }
  }

  function updateTabs(target) {
    changeCount(document.querySelector('.tab-link.active'), -1);
    var links = document.querySelectorAll('.tab-link');
    Array.prototype.forEach.call(links, function (link) {
      if (new RegExp('[?&]tab=' + target + '(&|$)').test(link.getAttribute('href') || '')) {
        changeCount(link, +1);
      }
    });
  }

  var COUNTED = ['.tab-link .count', '.category-filters:not(.sort-filters) .count',
    '.pager-total', '.pager-status', '.summary-card .kpi-value', '.summary-card .text-muted'];

  function refreshCounts() {
    // #203: the server's own page holds every count; copy them in place.
    return fetch(window.location.href, {credentials: 'same-origin',
                                        headers: {'Accept': 'text/html'}})
      .then(function (response) {
        return response.ok ? response.text() : null;
      })
      .then(function (html) {
        if (!html) {
          return;
        }
        var fresh = new DOMParser().parseFromString(html, 'text/html');
        COUNTED.forEach(function (selector) {
          var now = document.querySelectorAll(selector);
          var then = fresh.querySelectorAll(selector);
          if (now.length !== then.length) {
            return;
          }
          Array.prototype.forEach.call(now, function (element, index) {
            if (element.textContent !== then[index].textContent) {
              element.textContent = then[index].textContent;
            }
          });
        });
      })
      .catch(function () {
        // The counts stay as the tabs left them; the next page load fixes them.
      });
  }

  function isListRow(element) {
    return element && element.classList.contains('candidate-row') &&
      !element.classList.contains('cancelled-row');
  }

  function rowsAround(row) {
    // The rows of the same list, nearest first: after the row, then before.
    var after = [];
    var before = [];
    var next = row.nextElementSibling;
    while (next && (isListRow(next) || !next.classList.contains('section-title'))) {
      if (isListRow(next)) {
        after.push(next);
      }
      next = next.nextElementSibling;
    }
    var previous = row.previousElementSibling;
    while (previous && (isListRow(previous) || !previous.classList.contains('section-title'))) {
      if (isListRow(previous)) {
        before.push(previous);
      }
      previous = previous.previousElementSibling;
    }
    return after.concat(before);
  }

  function focusTarget(rows) {
    for (var index = 0; index < rows.length; index += 1) {
      var button = rows[index].querySelector('.row-actions button');
      if (button) {
        return {row: rows[index], element: button};
      }
    }
    var title = rows[0].querySelector('.candidate-title');
    if (title) {
      title.setAttribute('tabindex', '-1');
      return {row: rows[0], element: title};
    }
    return {row: rows[0], element: null};
  }

  function setBusy(row, busy, pressed) {
    Array.prototype.forEach.call(row.querySelectorAll('button'), function (button) {
      button.disabled = busy;
    });
    row.setAttribute('aria-busy', busy ? 'true' : 'false');
    if (pressed) {
      if (busy) {
        pressed.setAttribute('data-label', pressed.innerHTML);
        pressed.setAttribute('aria-busy', 'true');
        pressed.textContent = text('data-working') || pressed.textContent;
      } else if (pressed.hasAttribute('data-label')) {
        pressed.innerHTML = pressed.getAttribute('data-label');
        pressed.removeAttribute('data-label');
        pressed.removeAttribute('aria-busy');
      }
    }
    busyCount = Math.max(0, busyCount + (busy ? 1 : -1));
    if (busyCount) {
      document.documentElement.setAttribute('data-row-action-busy', 'true');
    } else {
      document.documentElement.removeAttribute('data-row-action-busy');
    }
  }

  function rowTitle(row) {
    var title = row.querySelector('.candidate-title');
    if (!title) {
      return '';
    }
    var clone = title.cloneNode(true);
    Array.prototype.forEach.call(clone.querySelectorAll('.candidate-year'), function (year) {
      year.parentNode.removeChild(year);
    });
    return clone.textContent.trim();
  }

  function moved(row, target, outcome) {
    var message = withTitle(rowTitle(row), outcome.message);
    var rows = rowsAround(row);
    row.parentNode.removeChild(row);
    if (!rows.length) {
      // The list is empty now: the page draws its own empty state, and the
      // outcome is shown again after the reload.
      reloadWith('success', message);
      return;
    }
    updateTabs(target);
    showOutcome('success', message);
    var focus = focusTarget(rows);
    focus.row.scrollIntoView({block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth'});
    if (focus.element) {
      focus.element.focus({preventScroll: true});
    }
    refreshCounts();
  }

  showStoredOutcome();

  document.addEventListener('submit', function (event) {
    var form = event.target;
    var target = form.getAttribute && form.getAttribute('data-moves-to');
    var row = target && form.closest('.candidate-row');
    if (!row) {
      return;
    }
    event.preventDefault();
    var pressed = event.submitter || form.querySelector('button');
    var body = new FormData(form);
    setBusy(row, true, pressed);
    fetch(form.action, {
      method: 'POST',
      body: body,
      credentials: 'same-origin',
      headers: {'X-Requested-With': 'fetch', 'Accept': 'application/json'}
    }).then(function (response) {
      var type = response.headers.get('Content-Type') || '';
      if (!response.ok || type.indexOf('application/json') === -1) {
        // It reached the server, which may have acted: never post it again.
        setBusy(row, false, pressed);
        reloadWith('error', text('data-unknown'));
        return null;
      }
      return response.json().then(function (outcome) {
        setBusy(row, false, pressed);
        if (!outcome || typeof outcome.message !== 'string') {
          reloadWith('error', text('data-unknown'));
        } else if (!outcome.ok) {
          showOutcome('error', withTitle(rowTitle(row), outcome.message));
          if (pressed) {
            pressed.focus();
          }
        } else {
          moved(row, target, outcome);
        }
      }, function () {
        setBusy(row, false, pressed);
        reloadWith('error', text('data-unknown'));
      });
    }, function () {
      // The request never reached the server: the ordinary post and redirect.
      setBusy(row, false, pressed);
      form.submit();
    });
  });
})();
