let lastArea;

for (const picker of document.querySelectorAll("[data-pickup-picker]")) {
  const coords = picker.querySelector("[data-coords]");
  const toggle = picker.querySelector("[data-toggle]");
  const clear = picker.querySelector("[data-clear]");
  const panel = picker.querySelector("[data-panel]");
  const status = picker.querySelector("[data-status]");
  const locate = picker.querySelector("[data-locate]");
  const provider = picker.dataset.provider;
  const address = picker.querySelector("[data-address]");
  let locationRequest = 0;
  let markers;
  let controller;
  let map;

  function selectPoint(point) {
    coords.value = [point.lat, point.lon].map(n => n.toFixed(6)).join(",");
    address.value = point.address;
    status.textContent = point.complete ? "Адрес подставлен. Сохраните форму."
      : "В каталоге неполный адрес. Дополните его перед сохранением.";
    closePanel();
    if (!point.complete) address.focus();
  }

  async function searchArea() {
    controller?.abort();
    markers.clearLayers();
    if (map.getZoom() < 13) {
      status.textContent = "Приблизьте карту до уровня района.";
      return;
    }
    const current = new AbortController();
    controller = current;
    const bbox = map.getBounds().toBBoxString();
    status.textContent = "Ищем пункты выдачи…";
    try {
      const response = await fetch(picker.dataset.url + "?bbox=" + encodeURIComponent(bbox),
        {signal: current.signal});
      if (!response.ok) throw new Error();
      const {points} = await response.json();
      if (current.signal.aborted) return;
      for (const point of points) {
        const label = point.address || "Адрес не указан";
        const icon = L.divIcon({className: "pickup-marker", iconSize: [28, 28],
          html: {ozon: "O", wb: "WB", yandex: "Я"}[provider]});
        const marker = L.marker([point.lat, point.lon], {icon, title: label, alt: label});
        marker.on("click", () => selectPoint(point)).addTo(markers);
      }
      status.textContent = points.length ? "Нажмите на метку нужного ПВЗ."
        : "В этой области каталог не нашёл ПВЗ. Передвиньте карту или введите адрес.";
    } catch (error) {
      if (!current.signal.aborted) status.textContent = "Каталог недоступен. Повторите поиск или введите адрес.";
    }
  }

  function refresh() {
    toggle.textContent = panel.hidden
      ? (coords.value ? "Изменить точку на карте" : "Указать на карте")
      : "Закрыть карту";
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    clear.hidden = !coords.value && !address?.value;
  }

  function closePanel() {
    locationRequest++;
    controller?.abort();
    panel.hidden = true;
    refresh();
    toggle.focus();
  }

  if (!window.L) continue;
  toggle.hidden = false;
  locate.hidden = !navigator.geolocation;
  address?.addEventListener("input", () => {
    if (!address.value.trim()) coords.value = "";
    refresh();
  });
  picker.querySelector("[data-search]")?.addEventListener("click", searchArea);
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
      if (provider) {
        markers = L.layerGroup().addTo(map);
        map.on("movestart", () => controller?.abort());
        map.on("moveend", () => {
          lastArea = {center: map.getCenter(), zoom: map.getZoom()};
          status.textContent = "Чтобы обновить метки, нажмите «Найти ПВЗ в этой области».";
        });
      } else {
        map.on("click", event => map.panTo(event.latlng, {animate: false}));
      }
    }
    map.invalidateSize();
    map.setView(coords.value ? coords.value.split(",").map(Number) : (lastArea?.center ?? [55.75124, 37.61842]),
      coords.value ? 17 : (lastArea?.zoom ?? 13), {animate: false});
    if (provider) searchArea();
    refresh();
  });

  locate.addEventListener("click", () => {
    const request = ++locationRequest;
    status.textContent = "Определяем местоположение…";
    navigator.geolocation.getCurrentPosition(position => {
      if (request !== locationRequest) return;
      map.setView([position.coords.latitude, position.coords.longitude], 16, {animate: false});
      if (provider) searchArea();
      else status.textContent = "Отметьте здание ПВЗ.";
    }, () => {
      if (request === locationRequest) status.textContent = "Не удалось определить местоположение. Передвиньте карту вручную.";
    }, {timeout: 10000});
  });

  picker.querySelector("[data-confirm]")?.addEventListener("click", () => {
    const {lat, lng} = map.getCenter().wrap();
    coords.value = [lat, lng].map(value => value.toFixed(6)).join(",");
    status.textContent = "Точка выбрана. Сохраните форму.";
    closePanel();
  });

  clear.addEventListener("click", () => {
    coords.value = "";
    if (address) address.value = "";
    status.textContent = "Метка убрана. Сохраните форму.";
    closePanel();
  });
}
