/* Move a Library row without reloading the page (#197).
 *
 * Owner: "Està bé anar a la seguent, però no recarregant tot". A row action
 * form that names the list its row goes to (data-moves-to) is sent in the
 * background with X-Requested-With: fetch; the server answers its outcome as
 * JSON instead of a redirect. On success the row leaves the list, the tab
 * counts follow, the outcome shows in the flash region and the focus moves to
 * the next row (or the previous one). On an error the row stays and the error
 * shows. Anything unexpected falls back to the ordinary post and redirect, so
 * the page works exactly as before without this script.
 */
(function () {
  'use strict';

  if (!window.fetch || !window.FormData || !Element.prototype.closest) {
    return;
  }

  var reduceMotion = window.matchMedia &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  function showOutcome(kind, message) {
    var template = document.querySelector('template[data-flash-template="' + kind + '"]');
    var main = document.querySelector('main');
    if (!template || !main) {
      return;
    }
    var region = main.querySelector('.flash-region');
    if (!region) {
      region = document.createElement('div');
      region.className = 'flash-region';
      main.insertBefore(region, main.firstChild);
    }
    region.innerHTML = '';
    var notice = template.content.firstElementChild.cloneNode(true);
    notice.querySelector('span').textContent = message;
    notice.querySelector('[data-dismiss-flash]').addEventListener('click', function () {
      if (notice.parentNode) {
        notice.parentNode.removeChild(notice);
      }
    });
    region.appendChild(notice);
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

  function neighbour(row) {
    var next = row.nextElementSibling;
    while (next && !next.classList.contains('candidate-row')) {
      next = next.nextElementSibling;
    }
    if (next) {
      return next;
    }
    var previous = row.previousElementSibling;
    while (previous && !previous.classList.contains('candidate-row')) {
      previous = previous.previousElementSibling;
    }
    return previous;
  }

  function setBusy(row, busy) {
    Array.prototype.forEach.call(row.querySelectorAll('button'), function (button) {
      button.disabled = busy;
    });
    row.setAttribute('aria-busy', busy ? 'true' : 'false');
  }

  document.addEventListener('submit', function (event) {
    var form = event.target;
    var target = form.getAttribute && form.getAttribute('data-moves-to');
    var row = target && form.closest('.candidate-row');
    if (!row) {
      return;
    }
    event.preventDefault();
    var body = new FormData(form);
    setBusy(row, true);
    fetch(form.action, {
      method: 'POST',
      body: body,
      credentials: 'same-origin',
      headers: { 'X-Requested-With': 'fetch', 'Accept': 'application/json' }
    }).then(function (response) {
      var type = response.headers.get('Content-Type') || '';
      if (!response.ok || type.indexOf('application/json') === -1) {
        throw new Error('unexpected answer');
      }
      return response.json();
    }).then(function (outcome) {
      if (!outcome.ok) {
        setBusy(row, false);
        showOutcome('error', outcome.message);
        return;
      }
      var next = neighbour(row);
      row.parentNode.removeChild(row);
      updateTabs(target);
      showOutcome('success', outcome.message);
      if (!next) {
        // The list is empty now: the page shows its own empty state.
        window.location.reload();
        return;
      }
      next.scrollIntoView({ block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth' });
      var focusable = next.querySelector('.row-actions button');
      if (focusable) {
        focusable.focus({ preventScroll: true });
      }
    }).catch(function () {
      // The ordinary post and redirect, exactly as without this script.
      setBusy(row, false);
      form.submit();
    });
  });
})();
