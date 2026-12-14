// promtchi store: catalog filters, product gallery, confirm prompts. No dependencies.
(function () {
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var lang = document.documentElement.lang || 'uz';
  var norm = function (s) { return String(s || '').toLowerCase().replace(/[ʼ'‘’`]/g, ''); };

  /* catalog */
  var grid = $('[data-grid]');
  if (grid) {
    var q = $('[data-search]'), fc = $('[data-f-cat]'), fk = $('[data-f-kind]'), so = $('[data-f-sort]');
    var count = $('[data-count]'), empty = $('[data-empty]');
    var items = $$('[data-item]', grid);
    items.forEach(function (el, i) { el.dataset.i = i; });
    var price = function (el) { return parseInt(el.dataset.price, 10) || 0; };
    var cmp = function (o) {
      if (o === 'price') return function (a, b) { return price(a) - price(b) || (+a.dataset.i) - (+b.dataset.i); };
      if (o === 'name') return function (a, b) { return a.dataset.name.localeCompare(b.dataset.name, lang); };
      return function (a, b) { return (+a.dataset.i) - (+b.dataset.i); };
    };
    var apply = function () {
      var term = norm(q && q.value.trim()), c = fc ? fc.value : '', k = fk ? fk.value : '', o = so ? so.value : 'def';
      var n = 0;
      items.slice().sort(cmp(o)).forEach(function (el) {
        var ok = (!c || el.dataset.cat === c) && (!k || el.dataset.kind === k) && (!term || norm(el.dataset.search).indexOf(term) !== -1);
        el.hidden = !ok;
        grid.appendChild(el);
        if (ok) n++;
      });
      if (count) count.textContent = n;
      if (empty) empty.hidden = n !== 0;
      grid.hidden = n === 0;
    };
    [q, fc, fk, so].forEach(function (el) { if (el) { el.addEventListener('input', apply); el.addEventListener('change', apply); } });
    $$('[data-pick-kind]').forEach(function (a) {
      a.addEventListener('click', function () { if (fk) { fk.value = a.dataset.pickKind; apply(); } });
    });
    $$('[data-cat-link]').forEach(function (a) {
      a.addEventListener('click', function () { if (fc) { fc.value = a.dataset.catLink; apply(); } });
    });
    var rs = $('[data-reset]');
    if (rs) rs.addEventListener('click', function () {
      if (q) q.value = ''; if (fc) fc.value = ''; if (fk) fk.value = ''; if (so) so.value = 'def';
      apply(); if (q) q.focus();
    });
    var hash = location.hash.match(/^#kind-(\w+)$/);
    if (hash && fk) fk.value = hash[1];
    apply();
  }

  /* product gallery */
  var main = $('[data-gallery-main]');
  if (main) {
    $$('[data-gallery-thumb]').forEach(function (b) {
      b.addEventListener('click', function () {
        main.src = b.dataset.galleryThumb;
        $$('[data-gallery-thumb]').forEach(function (x) { x.setAttribute('aria-pressed', String(x === b)); });
      });
    });
  }

  /* confirm before a form is sent */
  $$('form[data-confirm]').forEach(function (f) {
    f.addEventListener('submit', function (e) { if (!window.confirm(f.dataset.confirm)) e.preventDefault(); });
  });
})();
