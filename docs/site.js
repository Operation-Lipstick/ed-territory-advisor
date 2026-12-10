// Tabs for the project page. Each section is a view; the address (#market and
// so on) picks which one shows, so every tab can be linked to and the back
// button works. Without scripts every section shows, one after another.
(function () {
  document.documentElement.classList.add("js");
  var views = Array.prototype.slice.call(document.querySelectorAll(".view"));
  var tabs = Array.prototype.slice.call(document.querySelectorAll(".tab"));
  var ids = views.map(function (v) { return v.id; });

  function show(id, focus) {
    if (ids.indexOf(id) < 0) id = ids[0];
    views.forEach(function (v) { v.classList.toggle("on", v.id === id); });
    tabs.forEach(function (t) {
      var on = t.getAttribute("href") === "#" + id;
      t.classList.toggle("on", on);
      if (on) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
      if (on && t.scrollIntoView && window.matchMedia("(max-width: 900px)").matches) {
        t.scrollIntoView({ block: "nearest", inline: "center" });
      }
    });
    var v = document.getElementById(id);
    var title = v && v.querySelector(".vh");
    document.title = (title ? title.textContent + " | " : "") + "ED Territory Advisor";
    window.scrollTo(0, 0);
    if (focus && title) { title.setAttribute("tabindex", "-1"); title.focus({ preventScroll: true }); }
  }

  window.addEventListener("hashchange", function () { show(location.hash.slice(1), true); });
  show(location.hash.slice(1), false);
})();
