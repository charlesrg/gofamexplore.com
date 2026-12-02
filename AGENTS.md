# GoFamExplore Website Agent Guide

Read this guide before changing the website, galleries, travel map, or content. It records confirmed requirements and current repository facts so work can continue across agent sessions. Keep this file up to date when the user confirms new decisions.

## Project

This repository is a static website for the GoFamExplore family. The intended experience must work on desktop and smartphone screens. Keep implementation static HTML, CSS, and JavaScript unless the user asks to change that constraint. Prefer the existing visual language and local assets over introducing a framework or replacing the design wholesale.

The initial implementation exists: root `index.html` is the GoFamExplore home, with shared `styles.css` and separate `truck.html` and `carl.html` pages. The home page reads generated local route/photo data, draws travel routes, clusters geotagged photo markers, and supports preview/full-size image interactions. Carl's profile, results, progression, portfolio, setup, and Instagram section are migrated. The truck page presents the verified conversion specifications, build timeline, off-grid systems, habitat design, and portfolio imagery.

## Confirmed Site Structure

- Root `index.html` is the GoFamExplore home. It covers family travel, places visited, photo galleries, wingfoiling, mountain biking, and events the family hosts.
- `truck.html` is the Truck page for the truck and its verified build/specifications. It is generated from curated assets extracted from the canonical Google Slides PPTX export at `assets/truck/truck.pptx`.
- `carl.html` is Carl's page for his profile, portfolio photos, competition highlights, progression, partner pitch, current setup, and Instagram presence. Keep Carl's profile, gallery, results/events, and equipment setup together on the Carl page; do not split them into separate Carl pages unless the user changes this decision.
- Provide consistent navigation among GoFamExplore, Truck, and Carl. Keep navigation usable at phone widths; do not hide the only way to reach an area on small screens.
- Keep an Events link in the top navigation on every page, targeting `index.html#events`. Account for the sticky header when scrolling to the section.
- Keep the Instagram link `https://www.instagram.com/gofamexplore/` visible in the top navigation on every page, labeled `Instagram @gofamexplore`, and preserve its `noopener noreferrer` external-link protection.
- Carl's page also links to `https://www.instagram.com/carlfoiling/`. Keep the Instagram section immediately below "About Carl," with this Carl-specific link immediately above the preview. Use Instagram's official individual post/reel embed mechanism rather than an unofficial profile-feed scraper. Keep a designed local fallback card visible if Instagram blocks the iframe.
- Use `assets/GoFamExplore_script_logo_vinyl.svg` as the linked website logo in the top navigation on every page. Keep meaningful alt text and preserve the responsive logo sizing in `styles.css`.
- Travel destinations, hosted-event descriptions, and truck model/build/specification details must come from the user or an existing reliable project source. Never invent facts. Mark missing details as pending or ask the user.
- The root `events/` directory contains event images. The verified pair `weekly kids and family meetup in la ventana.txt` and `.png` describes a family/kids wingfoil meetup at Playa Central Launch Spot every Friday at 4:00 PM, followed by a kids dance party at 6:30 PM with DJ EquisBoquis. Treat the text file as authoritative. `Kids Downwind Thursdays Adventure.png` is another hosted event, every Thursday at 2:00 PM, as confirmed by the user.
- The generated travel-photo manifest is `assets/family/travels/photo-manifest.json`. It records EXIF GPS coordinates, capture times, original file paths, and generated preview paths for loose JPEG files under `assets/family/travels/pictures/`. Coordinates must stay tied to the source filenames and must not be replaced with inferred names. Regenerate the manifest after photo additions instead of editing coordinates manually.

## Travel Map Requirements

- The GoFamExplore home will show a map limited to North America, with the family's GPS tracks drawn on it.
- Use Leaflet with online OpenStreetMap tiles as the agreed direction. Keep required OpenStreetMap attribution visible. The basemap requires an internet connection; route and photo source data should remain local to the site.
- The map in `index.html` uses `travel-map.js`, Leaflet, Leaflet.markercluster, and OpenStreetMap tiles. It loads `routes.geojson` plus `photo-manifest.json`, draws cleaned and deduplicated route segments, restricts navigation to North America, clusters nearby photos, opens previews on marker hover or keyboard activation, and opens original images through `lightbox.js`.
- Travel GPS sources are under `assets/family/travels/gpslogger/`. The folder contains date-named `.gpx`, `.kml`, and `.zip` files; some dates have multiple formats. There is also a `gpslogger_test.xml` test artifact, not a track to display.
- Use GPX, KML, and GPX content inside ZIP archives as candidate route sources. Same-date filenames do not prove that files are duplicates. The generator requires overlapping timestamp windows and at least 98% bidirectional sampled-point coverage within 10 meters before deduplicating; retain distinct segments even if recorded on the same date.
- Split generated display geometry when a consecutive-point edge is more than 2 km or implies more than 150 km/h. Keep valid route sections on both sides of the gap; never connect across the unsafe edge.
- Omit an isolated point from generated display geometry when both of its adjacent edges meet the jump rule. Record it in `route-analysis.json`; never remove or modify it in the original GPS file.
- Treat negative, zero, or longer-than-24-hour elapsed GPS timestamps as diagnostic information. Derive route labels from the dominant timestamp cluster so an isolated old date cannot relabel an otherwise current route. Never silently interpolate timestamp gaps into a straight line.
- Keep original GPS files unchanged. If map rendering or payload size becomes a problem, generate separate optimized display data by simplifying points or grouping tracks. Never replace the source files with simplified output.
- Track locations should be displayed as recorded per the current user decision. Do not silently mask, trim, fuzz, or otherwise alter route locations. Be clear that published tracks expose the recorded route; ask before changing that behavior.
- Travel photos are stored under `assets/family/travels/pictures/`. Use embedded GPS/EXIF metadata for map placement. Only geotagged photos appear on the map; photos without location metadata may still appear in the gallery.
- Cluster nearby photo markers into mini previews. Clicking or keyboard-activating a cluster should zoom in and reveal its photos; clicking a photo preview should open a larger image. Keep these controls keyboard-accessible and provide meaningful accessible names.
- Because this is a static site, do not rely on server directory listing at runtime. Generate or maintain an explicit local manifest/GeoJSON for map routes and geotagged photos, and document how it is refreshed when source assets change.

### Refreshing Travel Map Data

1. Install the generator dependency with `python -m pip install -r requirements.txt`.
2. From the repository root, run `python scripts\build_travel_map.py` on Windows (or `python scripts/build_travel_map.py` on other systems).
3. Commit the regenerated `assets\family\travels\routes.geojson`, `assets\family\travels\route-analysis.json`, `assets\family\travels\photo-manifest.json`, and generated previews under `assets\family\travels\previews\` together with source changes.

The script parses loose `.gpx`/`.kml` files plus GPX members inside GPS ZIP archives. It scans top-level and nested loose JPEG/JPG images for EXIF GPS metadata and intentionally ignores image ZIP archives. It never modifies original GPS or image files. Empty and single-point exports are reported and omitted; malformed sources are only recovered when complete track points can be extracted, and recovered routes are marked as partial in GeoJSON.

`route-analysis.json` records every detected jump, display break, omitted isolated point, timestamp issue, and recurring jump coordinate. Use it to investigate future GPS logger artifacts after regeneration instead of editing generated route coordinates by hand.

### Refreshing Truck Portfolio Data

1. Export the current Google Slides presentation as PPTX and replace `assets\truck\truck.pptx`.
2. From the repository root, run `python scripts\build_truck_portfolio.py`.
3. Review `assets\truck\portfolio\manifest.json`, generated filenames/alt text, and any changed slide text. Update `truck.html` only for intentional presentation changes.
4. Commit the replacement PPTX, regenerated `assets\truck\portfolio\`, and reviewed `truck.html` changes together.

The generator reads the PPTX directly, records the source and each media member in the manifest, creates deterministic WebP assets, and removes stale generated files that are no longer selected. It does not require Google credentials or modify the original source export.

## Asset And Gallery Practices

- Preserve user-provided source assets. Do not delete or overwrite GPS logs, photos, or archives to remove duplicates; omit confirmed duplicates from generated display data instead.
- Use descriptive, URL-safe filenames and relative paths for new web assets. Existing folder names and filenames may contain spaces or mixed case; match exact casing in references.
- The current pages reference local image files and use `lightbox.js` for image previews. When migrating older content, extract any embedded base64 images to appropriate local files instead of copying data URLs into pages, and verify every image loads.
- Keep the lightbox stacking level above Leaflet's marker, popup, tooltip, and control layers. The map uses Leaflet layers up to `z-index: 1000`; the lightbox currently uses `z-index: 2000`.
- Inspect image metadata before assigning map locations. Do not infer a photo's GPS location from its filename or visual content.
- Gallery photos should have useful alt text based on known content. Do not fabricate people, locations, or events that cannot be confirmed.

## Content Migration Notes

The original root page contained Carl's profile, stats, competition highlights, skills/progression, team-rider pitch, gear setup, a family-travel/support banner, and a family-adventure gallery. Consult the original content in Git history when continuing the migration: family content belongs on the GoFamExplore home and Carl-specific content belongs on the Carl page. Reuse existing factual Carl copy/results when appropriate, and verify details before changing time-sensitive claims.

Current Carl facts confirmed by the user on 2026-12-01:

- Carl Gomes is 11 years old, was born in NYC, started riding in Cabarete, Dominican Republic, and developed his jibes and tacks in Florida, USA. He has competed for 2 years and is now a multiple-event winner.
- Competition highlights: 2026 Cortez Crown — Amateur Winner; 2026 Bridge of the Gods — Amateur Winner; Baja Big Air — Wing Category Winner; Lighthouse 1000 — Downwinder Participant; Grom Fest 2025 — First Competition.
- He is currently landing Palaus, Raleys, 360s, Front Flips, Double Palaus, and Palau 360s. He is working on 720s and backflips, with a goal to land both at Grom Fest 2026.
- His current setup is Duotone + Armstrong. Board: Armstrong WING FG34. Foilset: Duotone D/LAB with POP650 with 160 Stab. Link the brand names to `https://www.duotonesports.com/` and `https://www.armstrongfoils.com/`.
- Approved partnership themes are the family's authentic adventure story, youth inspiration/progression, social content and brand visibility, event participation/representation, and dedicated family support.

Existing visual conventions include an ink/white/gold palette, responsive layouts, and a max-width content wrapper. Preserve the design system's useful contrast and responsive navigation.

## Publishing

- GitHub Pages serves `gofamexplore.com` using `.github/workflows/pages.yml`. The workflow runs on pushes to `main`, manual dispatch, the `gofamreact-updated` repository dispatch, and a daily schedule. It checks out `charlesrg/gofamreact` into `gofamreact/` and publishes it alongside this site at `/gofamreact`.
- If a deployment fails, inspect the Actions run and verify the live site and relevant assets after a successful deployment. Previously, a run uploaded its Pages artifact but the deploy step could not find it; rerunning that same run then found duplicate artifact names. The workflow now uses an attempt-specific artifact name, waits for the uploaded artifact to appear in the GitHub API, and allows a short propagation window before `deploy-pages` queries its own metadata endpoint.
- Use a local HTTP server when testing the site, because the home page fetches its photo manifest. Leaflet and OpenStreetMap tiles require internet access.

## Working And Verification Rules

- Inspect the current files and git working tree before editing. Preserve user changes; do not reset, clean, or overwrite unrelated work.
- Keep changes scoped and static-host friendly. Use semantic HTML, responsive CSS, descriptive titles/descriptions, accessible focus states, and working relative links.
- After changing route processing, validate generated GeoJSON/manifest structure and check representative routes from each source format. Confirm true duplicates do not render twice and distinct same-day tracks remain.
- After changing photo processing, verify metadata-derived coordinates, missing-metadata behavior, thumbnail/full-size links, and marker clustering.
- Test every page at phone, tablet, and desktop widths. Check for horizontal overflow, clipped text, overlapping content, visible map attribution, and usable keyboard controls.
- If adding trip details, hosted events, or truck specifications, cite/derive them from user-provided facts or existing project content; otherwise leave a clear placeholder or ask.

## Pending Inputs

- Specific travel destinations and trip descriptions.
- Additional details and dates for events GoFamExplore hosts beyond the confirmed Friday and Thursday weekly events.
- Any preferred names/descriptions for map stops or GPS recordings beyond their date-based filenames.
- Rerun the travel map generator after additional GPS/photo sources are added.