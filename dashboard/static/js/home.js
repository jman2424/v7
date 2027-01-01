"use strict";

// The question box opens the real customer widget and asks the question there.
(function () {
  var pending = "";
  var readyFrame = null;
  var widget = function () { return document.querySelector('[id^="v7-widget-"][id$="-root"]'); };
  var deliver = function () {
    var root = widget();
    var frame = root && root.querySelector("iframe");
    if (!pending || !frame || readyFrame !== frame.contentWindow) return;
    readyFrame.postMessage({ type: "V7_WIDGET_ASK", text: pending }, window.location.origin);
    pending = "";
  };
  window.addEventListener("message", function (event) {
    var root = widget();
    var frame = root && root.querySelector("iframe");
    if (!frame || event.source !== frame.contentWindow || event.origin !== window.location.origin) return;
    if (event.data && event.data.type === "V7_WIDGET_READY") {
      readyFrame = frame.contentWindow;
      deliver();
    }
  });
  var open = function (question) {
    var root = widget();
    var launcher = root && root.querySelector("button");
    if (!launcher) { window.location.href = "/contact"; return; }
    pending = (question || "").trim();
    var frame = root.querySelector("iframe");
    if (!frame || frame.style.display === "none") launcher.click();
    deliver();
  };
  var form = document.querySelector("[data-ask-form]");
  if (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var field = form.querySelector("input");
      open(field.value);
      field.value = "";
    });
  }
  document.querySelectorAll("[data-ask]").forEach(function (button) {
    button.addEventListener("click", function () { open(button.textContent); });
  });
})();

// Links such as /#enquiry-example point at a folded section: unfold it.
(function () {
  var unfold = function () {
    var target = window.location.hash.length > 1 && document.getElementById(window.location.hash.slice(1));
    if (target && target.tagName === "DETAILS") target.open = true;
  };
  window.addEventListener("hashchange", unfold);
  unfold();
})();
