// Progressive enhancements: everything works without JavaScript.
(function () {
  "use strict";

  var DRAFT_PREFIX = "generator-tool:draft:";

  function storage() {
    try { return window.localStorage; } catch (e) { return null; }
  }

  // Show a progress state while a generation request is running.
  document.querySelectorAll("form[data-generate]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (form.dataset.busy === "1") { event.preventDefault(); return; }
      form.dataset.busy = "1";
      var button = form.querySelector("button[type=submit][data-busy-label]");
      if (button) {
        button.disabled = true;
        button.textContent = button.dataset.busyLabel;
      }
      var status = form.querySelector(".generating");
      if (status) { status.hidden = false; }
    });
  });

  // Keep generator answers in this browser so nothing is lost on signup or refresh.
  document.querySelectorAll("form[data-draft]").forEach(function (form) {
    var store = storage();
    if (!store) { return; }
    var key = DRAFT_PREFIX + form.dataset.draft;
    var fields = Array.prototype.filter.call(form.elements, function (el) {
      return el.name && el.name !== "csrf_token" && el.type !== "submit" && el.type !== "hidden";
    });

    // Fresh forms have empty text fields; if the server filled any (validation
    // errors, "edit answers"), its values win over the saved draft.
    var serverFilled = fields.some(function (el) {
      var isText = el.tagName === "TEXTAREA" || el.type === "text" || el.type === "email";
      return isText && el.defaultValue.trim() !== "";
    });
    if (!serverFilled) {
      try {
        var saved = JSON.parse(store.getItem(key) || "null");
        if (saved) {
          fields.forEach(function (el) {
            if (Object.prototype.hasOwnProperty.call(saved, el.name)) { el.value = saved[el.name]; }
          });
        }
      } catch (e) { store.removeItem(key); }
    }

    var timer = null;
    form.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var data = {};
        fields.forEach(function (el) { data[el.name] = el.value; });
        try { store.setItem(key, JSON.stringify(data)); } catch (e) { /* quota or private mode */ }
      }, 300);
    });
  });

  // A freshly generated document clears the draft it came from.
  document.querySelectorAll("[data-clear-draft]").forEach(function (el) {
    var store = storage();
    if (store && el.dataset.clearDraft) { store.removeItem(DRAFT_PREFIX + el.dataset.clearDraft); }
  });

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.dataset.confirm)) { event.preventDefault(); }
    });
  });
})();
