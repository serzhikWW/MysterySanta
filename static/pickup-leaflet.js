function pickupMapReady() {
  if (!window.L) throw new Error("Leaflet unavailable");
}

function createPickupMap(element, center, zoom, provider, events) {
  const map = L.map(element, {center, zoom, minZoom: 2, maxBounds: [[-85.051128, -180], [85.051128, 180]]});
  map.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, noWrap: true, referrerPolicy: "origin",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  const markers = L.layerGroup().addTo(map);
  const getCenter = () => {
    const {lat, lng} = map.getCenter().wrap();
    return [lat, lng];
  };
  if (provider) {
    map.on("movestart", events.start);
    map.on("moveend", () => events.moved(getCenter(), map.getZoom()));
  } else {
    map.on("click", event => map.panTo(event.latlng, {animate: false}));
  }
  return {
    center: getCenter, getZoom: () => map.getZoom(),
    bounds() {
      const area = map.getBounds();
      return [area.getWest(), area.getSouth(), area.getEast(), area.getNorth()];
    },
    setView: (position, level) => map.setView(position, level, {animate: false}),
    resize: () => map.invalidateSize(),
    clearMarkers: () => markers.clearLayers(),
    addPoint(point, select) {
      const label = point.address || "Адрес не указан";
      const icon = L.icon({iconUrl: element.closest("[data-pickup-picker]").dataset.icon,
        iconSize: [36, 40], iconAnchor: [18, 38]});
      L.marker([point.lat, point.lon], {icon, title: label, alt: label}).on("click", select).addTo(markers);
    },
  };
}
