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
  let controller;
  let searchTimer;
  let map;

  function selectPoint(point) {
    coords.value = [point.lat, point.lon].map(n => n.toFixed(6)).join(",");
    address.value = point.address;
    status.textContent = point.complete ? "Адрес подставлен. Сохраните форму."
      : "В каталоге неполный адрес. Дополните его перед сохранением.";
    closePanel();
    if (!point.complete) address.focus();
  }

  function cancelSearch() {
    clearTimeout(searchTimer);
    controller?.abort();
  }

  function scheduleSearch() {
    cancelSearch();
    if (!panel.hidden) searchTimer = setTimeout(searchArea, 350);
  }

  async function searchArea() {
    map.clearMarkers();
    if (map.getZoom() < 13) {
      status.textContent = "Приблизьте карту до уровня района.";
      return;
    }
    const current = new AbortController();
    controller = current;
    const bbox = map.bounds().join(",");
    status.textContent = "Ищем пункты выдачи…";
    try {
      const response = await fetch(picker.dataset.url + "?bbox=" + encodeURIComponent(bbox),
        {signal: current.signal});
      if (!response.ok) throw new Error();
      const {points} = await response.json();
      if (current.signal.aborted) return;
      for (const point of points) {
        map.addPoint(point, () => selectPoint(point));
      }
      status.textContent = points.length ? "Нажмите на метку нужного ПВЗ."
        : "В этой области каталог не нашёл ПВЗ. Передвиньте карту или введите адрес.";
    } catch (error) {
      if (!current.signal.aborted) status.textContent = "Каталог недоступен. Передвиньте карту, чтобы повторить поиск, или введите адрес.";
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
    cancelSearch();
    panel.hidden = true;
    refresh();
    toggle.focus();
  }

  toggle.hidden = false;
  locate.hidden = !navigator.geolocation;
  address?.addEventListener("input", () => {
    if (!address.value.trim()) coords.value = "";
    refresh();
  });
  refresh();

  toggle.addEventListener("click", async () => {
    if (!panel.hidden) {
      closePanel();
      return;
    }
    panel.hidden = false;
    status.textContent = "";
    refresh();
    const generation = locationRequest;
    const center = coords.value ? coords.value.split(",").map(Number) : (lastArea?.center ?? [55.75124, 37.61842]);
    const zoom = coords.value ? 17 : (lastArea?.zoom ?? 13);
    try {
      if (!map) {
        status.textContent = "Загружаем карту…";
        await pickupMapReady();
        if (generation !== locationRequest) return;
        map = createPickupMap(picker.querySelector("[data-map]"), center, zoom, provider, {
          start: cancelSearch,
          moved(newCenter, newZoom) {
            lastArea = {center: newCenter, zoom: newZoom};
            scheduleSearch();
          },
        });
        status.textContent = "";
      } else {
        map.resize();
        map.setView(center, zoom);
      }
    } catch {
      if (generation !== locationRequest) return;
      closePanel();
      status.textContent = "Карта не загрузилась. Попробуйте ещё раз или введите адрес вручную.";
      return;
    }
    if (provider) scheduleSearch();
    refresh();
  });

  locate.addEventListener("click", () => {
    if (!map) return;
    const request = ++locationRequest;
    status.textContent = "Определяем местоположение…";
    navigator.geolocation.getCurrentPosition(position => {
      if (request !== locationRequest) return;
      map.setView([position.coords.latitude, position.coords.longitude], 16);
      if (provider) scheduleSearch();
      else status.textContent = "Отметьте здание ПВЗ.";
    }, () => {
      if (request === locationRequest) status.textContent = "Не удалось определить местоположение. Передвиньте карту вручную.";
    }, {timeout: 10000});
  });

  picker.querySelector("[data-confirm]")?.addEventListener("click", () => {
    if (!map) return;
    coords.value = map.center().map(value => value.toFixed(6)).join(",");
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
