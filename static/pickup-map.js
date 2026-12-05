for (const picker of document.querySelectorAll("[data-pickup-picker]")) {
  const coords = picker.querySelector("[name=pickup_coords]");
  const toggle = picker.querySelector("[data-toggle]");
  const clear = picker.querySelector("[data-clear]");
  const panel = picker.querySelector("[data-panel]");
  const status = picker.querySelector("[data-status]");
  const locate = picker.querySelector("[data-locate]");
  let map;
  let locationRequest = 0;

  function refresh() {
    toggle.textContent = panel.hidden
      ? (coords.value ? "Изменить точку на карте" : "Указать на карте")
      : "Закрыть карту";
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    clear.hidden = !coords.value;
  }

  function closePanel() {
    locationRequest++;
    panel.hidden = true;
    refresh();
    toggle.focus();
  }

  if (!window.L) continue;
  toggle.hidden = false;
  locate.hidden = !navigator.geolocation;
  refresh();

  toggle.addEventListener("click", () => {
    if (!panel.hidden) {
      closePanel();
      return;
    }
    panel.hidden = false;
    status.textContent = "";
    if (!map) {
      map = L.map(picker.querySelector("[data-map]"), {
        minZoom: 2, maxBounds: [[-85.051128, -180], [85.051128, 180]],
      });
      const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, noWrap: true, referrerPolicy: "origin",
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      }).addTo(map);
      tiles.on("tileerror", () => {
        status.textContent = "Часть карты не загрузилась. Можно указать адрес вручную.";
      });
      map.on("click", event => map.panTo(event.latlng, {animate: false}));
    }
    map.invalidateSize();
    map.setView(coords.value ? coords.value.split(",").map(Number) : [55.75124, 37.61842],
      coords.value ? 17 : 10, {animate: false});
    refresh();
  });

  locate.addEventListener("click", () => {
    const request = ++locationRequest;
    status.textContent = "Определяем местоположение…";
    navigator.geolocation.getCurrentPosition(position => {
      if (request !== locationRequest) return;
      map.setView([position.coords.latitude, position.coords.longitude], 16);
      status.textContent = "Отметьте здание ПВЗ.";
    }, () => {
      if (request === locationRequest) status.textContent = "Не удалось определить местоположение. Передвиньте карту вручную.";
    }, {timeout: 10000});
  });

  picker.querySelector("[data-confirm]").addEventListener("click", () => {
    const {lat, lng} = map.getCenter().wrap();
    coords.value = [lat, lng].map(value => value.toFixed(6)).join(",");
    status.textContent = "Точка выбрана. Сохраните форму.";
    closePanel();
  });

  clear.addEventListener("click", () => {
    coords.value = "";
    status.textContent = "Метка убрана. Сохраните форму.";
    closePanel();
  });
}
