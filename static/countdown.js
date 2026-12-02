// Живой обратный отсчёт до полуночи даты обмена (в часовом поясе пользователя).
// Без JS страница показывает серверный текст «N дней».
(function () {
  "use strict";
  var el = document.getElementById("countdown");
  if (!el) return;
  var parts = (el.getAttribute("data-date") || "").split("-").map(Number);
  if (parts.length !== 3 || parts.some(isNaN)) return;
  var target = new Date(parts[0], parts[1] - 1, parts[2], 0, 0, 0);

  function plural(n, f) {
    var a = n % 10, b = n % 100;
    if (a === 1 && b !== 11) return f[0];
    if (a >= 2 && a <= 4 && (b < 12 || b > 14)) return f[1];
    return f[2];
  }
  function pad(n) { return (n < 10 ? "0" : "") + n; }

  function tick() {
    var now = new Date();
    var diff = Math.ceil((target - now) / 1000);
    if (diff <= 0) {
      var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      el.previousElementSibling.textContent = target.getTime() === today.getTime()
        ? "Обмен сегодня" : "Дата обмена прошла";
      el.hidden = true;
      return;
    }
    var d = Math.floor(diff / 86400);
    var h = Math.floor(diff % 86400 / 3600);
    var m = Math.floor(diff % 3600 / 60);
    var s = diff % 60;
    el.textContent = d + " " + plural(d, ["день", "дня", "дней"]) + " " +
      pad(h) + ":" + pad(m) + ":" + pad(s);
    setTimeout(tick, 1000);
  }
  tick();
})();
