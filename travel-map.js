(() => {
  const routesUrl = 'assets/family/travels/routes.geojson';
  const photosUrl = 'assets/family/travels/photo-manifest.json';
  const mapElement = document.querySelector('#map');
  const statusElement = document.querySelector('#map-status');

  if (!mapElement || !statusElement) return;

  if (!window.L || !window.L.markerClusterGroup) {
    statusElement.textContent = 'The interactive map could not load.';
    statusElement.classList.add('map-status-error');
    return;
  }

  const northAmericaBounds = L.latLngBounds([5, -170], [85, -45]);
  const map = L.map(mapElement, {
    maxBounds: northAmericaBounds,
    maxBoundsViscosity: 0.9,
    minZoom: 3,
    maxZoom: 18,
  }).setView([39, -100], 4);

  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors',
  }).addTo(map);

  const photoClusters = L.markerClusterGroup({
    maxClusterRadius: 46,
    showCoverageOnHover: false,
    spiderfyOnMaxZoom: true,
    zoomToBoundsOnClick: true,
    iconCreateFunction: createClusterIcon,
  });

  function formatDate(value) {
    if (!value) return 'Date unavailable';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(date);
  }

  function routePopup(feature) {
    const container = document.createElement('div');
    const title = document.createElement('strong');
    const details = document.createElement('p');
    title.textContent = feature.properties.name;
    details.textContent = `${formatDate(feature.properties.startTime)} to ${formatDate(feature.properties.endTime)}`;
    if (feature.properties.sourcePartial) {
      details.textContent += '. This route uses complete points recovered from a truncated source.';
    }
    if (feature.properties.displayBreakCount || feature.properties.omittedPointCount) {
      details.textContent += ` ${feature.properties.displayBreakCount} unsafe connection${feature.properties.displayBreakCount === 1 ? '' : 's'} and ${feature.properties.omittedPointCount} isolated GPS point${feature.properties.omittedPointCount === 1 ? '' : 's'} excluded from the displayed path.`;
    }
    container.className = 'travel-route-popup';
    container.append(title, details);
    return container;
  }

  function addRoutes(routeData) {
    return L.geoJSON(routeData, {
      style: feature => ({
        color: '#176f72',
        weight: 3,
        opacity: feature.properties.sourcePartial ? 0.65 : 0.82,
        dashArray: feature.properties.sourcePartial ? '6 6' : undefined,
      }),
      onEachFeature: (feature, routeLayer) => {
        routeLayer.bindTooltip(feature.properties.name, {
          sticky: true,
          direction: 'top',
        });
        routeLayer.bindPopup(routePopup(feature), { maxWidth: 280 });
      },
    }).addTo(map);
  }

  function photoPopup(photo) {
    const link = document.createElement('a');
    const image = document.createElement('img');
    const caption = document.createElement('span');
    link.className = 'travel-photo-popup-link';
    link.href = photo.file;
    link.dataset.lightboxSrc = photo.file;
    link.dataset.lightboxAlt = photo.alt;
    link.setAttribute('aria-label', `${photo.alt}. Open full-size image.`);
    image.src = photo.preview;
    image.alt = photo.alt;
    image.width = 240;
    image.height = 180;
    caption.textContent = photo.captured
      ? `View full photo · ${formatDate(photo.captured)}`
      : 'View full photo';
    link.append(image, caption);
    return link;
  }

  function photoMarkerIcon(photo) {
    const wrapper = document.createElement('span');
    const image = document.createElement('img');
    wrapper.className = 'travel-photo-pin';
    wrapper.setAttribute('role', 'img');
    wrapper.setAttribute('aria-label', photo.alt);
    image.src = photo.preview;
    image.alt = '';
    image.loading = 'lazy';
    wrapper.appendChild(image);
    return L.divIcon({
      className: 'travel-photo-marker',
      html: wrapper,
      iconSize: [48, 48],
      iconAnchor: [24, 48],
      popupAnchor: [0, -46],
    });
  }

  function createClusterIcon(cluster) {
    const markers = cluster.getAllChildMarkers();
    const wrapper = document.createElement('span');
    const previews = document.createElement('span');
    const count = document.createElement('span');
    wrapper.className = 'travel-photo-cluster';
    wrapper.setAttribute(
      'aria-label',
      `${markers.length} geotagged travel photos. Activate to zoom in.`
    );
    previews.className = 'travel-photo-cluster-previews';
    markers.slice(0, 3).forEach(marker => {
      const image = document.createElement('img');
      image.src = marker.options.photo.preview;
      image.alt = '';
      previews.appendChild(image);
    });
    count.className = 'travel-photo-cluster-count';
    count.textContent = String(markers.length);
    wrapper.append(previews, count);
    return L.divIcon({
      className: 'travel-photo-cluster-marker',
      html: wrapper,
      iconSize: [62, 54],
      iconAnchor: [31, 54],
    });
  }

  function addPhotos(photoData) {
    photoData.photos.forEach(photo => {
      const marker = L.marker([photo.latitude, photo.longitude], {
        icon: photoMarkerIcon(photo),
        keyboard: true,
        title: photo.alt,
        photo,
      }).bindPopup(photoPopup(photo), {
        closeButton: true,
        maxWidth: 280,
        minWidth: 220,
        autoPanPaddingTopLeft: [18, 18],
        autoPanPaddingBottomRight: [18, 18],
      });
      marker.on('mouseover click', () => marker.openPopup());
      marker.on('add', () => {
        const element = marker.getElement();
        if (element) element.setAttribute('aria-label', photo.alt);
      });
      photoClusters.addLayer(marker);
    });
    photoClusters.addTo(map);
    return photoClusters;
  }

  async function fetchJson(url) {
    const response = await fetch(url);
    if (!response.ok) {
      throw new Error(`${url} returned ${response.status}`);
    }
    return response.json();
  }

  Promise.all([fetchJson(routesUrl), fetchJson(photosUrl)])
    .then(([routeData, photoData]) => {
      const routeLayer = addRoutes(routeData);
      const photoLayer = addPhotos(photoData);
      const bounds = L.latLngBounds([]);
      bounds.extend(routeLayer.getBounds());
      bounds.extend(photoLayer.getBounds());
      if (bounds.isValid()) {
        map.fitBounds(bounds.pad(0.05), { maxZoom: 11 });
      }
      statusElement.textContent = `${routeData.features.length} travel routes and ${photoData.photos.length} geotagged photos loaded.`;
      mapElement.classList.add('map-ready');
      window.setTimeout(() => map.invalidateSize(), 0);
    })
    .catch(error => {
      console.error('Travel map data failed to load:', error);
      statusElement.textContent = 'The family map data could not be loaded. Please refresh to try again.';
      statusElement.classList.add('map-status-error');
    });

  window.addEventListener('resize', () => map.invalidateSize());
})();
