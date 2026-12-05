function pickupMapReady() {
  if (!window.ymaps) throw new Error("Yandex Maps unavailable");
  return ymaps.ready();
}

function createPickupMap(element, center, zoom, provider, events) {
  const map = new ymaps.Map(element, {center, zoom, controls: ["zoomControl"]}, {
    minZoom: 2, maxZoom: 19, yandexMapDisablePoiInteractivity: true,
  });
  if (provider) {
    map.events.add("actionbegin", events.start);
    map.events.add("boundschange", () => events.moved(map.getCenter(), map.getZoom()));
  } else {
    map.events.add("click", event => map.setCenter(event.get("coords")));
  }
  return {
    center: () => map.getCenter(), getZoom: () => map.getZoom(),
    bounds() {
      const [[south, west], [north, east]] = map.getBounds();
      return [west, south, east, north];
    },
    resize: () => map.container.fitToViewport(),
    setView: (position, level) => map.setCenter(position, level),
    clearMarkers: () => map.geoObjects.removeAll(),
    addPoint(point, select) {
      const marker = new ymaps.Placemark([point.lat, point.lon], {}, {
        iconLayout: "default#image",
        iconImageHref: element.closest("[data-pickup-picker]").dataset.icon,
        iconImageSize: [36, 40],
        iconImageOffset: [-18, -38],
        openBalloonOnClick: false,
      });
      marker.events.add("click", select);
      map.geoObjects.add(marker);
    },
  };
}
