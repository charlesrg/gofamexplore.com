#!/usr/bin/env python3

import argparse
import hashlib
import io
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "assets" / "truck" / "truck.pptx"
DEFAULT_OUTPUT = ROOT / "assets" / "truck" / "portfolio"

DRAWING_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
RELATIONSHIP_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_RELATIONSHIP_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


ASSET_SPECS = {
    (6, 1): ("original-specifications", "diagram", "Original M1083 truck specification diagram"),
    (7, 1): ("before-military-truck", "photo", "Original green military truck before conversion"),
    (7, 2): ("completed-truck-side", "photo", "Completed expedition truck viewed from the side"),
    (7, 3): ("completed-truck-rear-side", "photo", "Completed expedition truck viewed from the rear side"),
    (7, 4): ("completed-truck-rear", "photo", "Rear exterior of the completed expedition habitat"),
    (7, 5): ("original-cargo-truck-front", "photo", "Original military cargo truck viewed from the front corner"),
    (7, 6): ("original-cargo-truck-angle", "photo", "Original military cargo truck viewed at a second angle"),
    (8, 1): ("auction-truck", "photo", "Military truck at the time of auction purchase"),
    (8, 2): ("removing-military-box", "photo", "Removing the original military box from the truck"),
    (8, 3): ("bare-chassis", "photo", "Bare M1083 chassis after the military box was removed"),
    (9, 1): ("design-drawing", "diagram", "Expedition habitat design drawing"),
    (9, 2): ("habitat-model", "diagram", "Expedition habitat structural model"),
    (10, 1): ("habitat-construction-front", "photo", "Front view of the habitat under construction"),
    (10, 2): ("habitat-construction-detail", "photo", "Construction detail for the habitat box"),
    (12, 1): ("habitat-power-system", "diagram", "Habitat power system wiring diagram"),
    (13, 1): ("alternator-charge-system", "diagram", "Alternator charge system diagram"),
    (14, 1): ("ac-dc-distribution", "diagram", "AC and DC distribution wiring diagram"),
    (16, 1): ("plumbing-system", "diagram", "Habitat plumbing system diagram"),
    (17, 1): ("water-heating-system", "diagram", "Water heating system diagram"),
    (18, 1): ("water-heating-controls", "diagram", "Water heating electrical control diagram"),
    (19, 1): ("water-tank-layout", "diagram", "Water tank installation layout"),
    (22, 1): ("habitat-subframe-layout", "diagram", "Habitat box and subframe layout"),
    (22, 2): ("habitat-side-elevation", "diagram", "Habitat box side elevation drawing"),
    (22, 3): ("habitat-floor-plan", "diagram", "Expedition habitat floor plan"),
    (23, 1): ("interior-kitchen-elevations", "diagram", "Kitchen and interior wall elevation drawings"),
    (23, 2): ("interior-side-layout", "diagram", "Habitat side layout and interior elevation drawings"),
    (23, 3): ("interior-furniture-layout", "diagram", "Dinette and interior furniture layout drawings"),
    (23, 4): ("interior-bunk-layout", "diagram", "Interior sleeping-area design drawings"),
    (24, 1): ("bunk-beds", "diagram", "Bunk bed construction drawings"),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract reviewed truck portfolio assets and source text from a PPTX export."
    )
    parser.add_argument(
        "source",
        nargs="?",
        type=Path,
        default=DEFAULT_SOURCE,
        help=f"Exported PPTX source (default: {DEFAULT_SOURCE.relative_to(ROOT)})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Generated asset directory (default: {DEFAULT_OUTPUT.relative_to(ROOT)})",
    )
    return parser.parse_args()


def slide_number(entry_name: str) -> int:
    match = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", entry_name)
    if not match:
        raise ValueError(f"Unexpected slide path: {entry_name}")
    return int(match.group(1))


def normalized_target(owner: str, target: str) -> str:
    parts = (PurePosixPath(owner).parent / target).parts
    normalized: list[str] = []
    for part in parts:
        if part == "..":
            normalized.pop()
        elif part != ".":
            normalized.append(part)
    return "/".join(normalized)


def slide_relationships(archive: ZipFile, number: int) -> dict[str, str]:
    relationship_path = f"ppt/slides/_rels/slide{number}.xml.rels"
    if relationship_path not in archive.namelist():
        return {}

    root = ElementTree.fromstring(archive.read(relationship_path))
    return {
        relationship.attrib["Id"]: relationship.attrib["Target"]
        for relationship in root.findall(f"{{{PACKAGE_RELATIONSHIP_NS}}}Relationship")
    }


def slide_text(root: ElementTree.Element) -> list[str]:
    return [
        node.text.strip()
        for node in root.findall(f".//{{{DRAWING_NS}}}t")
        if node.text and node.text.strip()
    ]


def optimize_image(data: bytes, kind: str) -> tuple[bytes, int, int]:
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        width, height = image.size
        maximum = 2000 if kind == "photo" else 2200
        if max(width, height) > maximum:
            scale = maximum / max(width, height)
            image = image.resize(
                (round(width * scale), round(height * scale)),
                Image.Resampling.LANCZOS,
            )

        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA" if "transparency" in image.info else "RGB")

        destination = io.BytesIO()
        image.save(
            destination,
            format="WEBP",
            quality=88 if kind == "photo" else 92,
            method=6,
            lossless=kind == "diagram",
        )
        return destination.getvalue(), image.width, image.height


def build_portfolio(source: Path, output: Path) -> dict[str, Any]:
    if not source.is_file():
        raise FileNotFoundError(f"Portfolio source not found: {source}")

    output.mkdir(parents=True, exist_ok=True)
    expected_files = {"manifest.json"}
    assets: list[dict[str, Any]] = []
    slides: list[dict[str, Any]] = []

    try:
        with ZipFile(source) as archive:
            slide_paths = sorted(
                (
                    name
                    for name in archive.namelist()
                    if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
                ),
                key=slide_number,
            )
            for slide_path in slide_paths:
                number = slide_number(slide_path)
                root = ElementTree.fromstring(archive.read(slide_path))
                relationships = slide_relationships(archive, number)
                text = slide_text(root)
                images: list[dict[str, Any]] = []

                for image_number, blip in enumerate(
                    root.findall(f".//{{{DRAWING_NS}}}blip"), start=1
                ):
                    relationship_id = blip.attrib.get(f"{{{RELATIONSHIP_NS}}}embed")
                    if not relationship_id or relationship_id not in relationships:
                        continue

                    source_name = normalized_target(
                        slide_path, relationships[relationship_id]
                    )
                    source_data = archive.read(source_name)
                    image_entry = {
                        "image_number": image_number,
                        "source_member": source_name,
                        "source_sha256": hashlib.sha256(source_data).hexdigest(),
                    }
                    spec = ASSET_SPECS.get((number, image_number))
                    if spec:
                        slug, kind, alt = spec
                        generated_data, width, height = optimize_image(source_data, kind)
                        filename = f"slide-{number:02d}-{image_number:02d}-{slug}.webp"
                        (output / filename).write_bytes(generated_data)
                        expected_files.add(filename)
                        image_entry.update(
                            {
                                "file": filename,
                                "kind": kind,
                                "alt": alt,
                                "width": width,
                                "height": height,
                                "bytes": len(generated_data),
                                "sha256": hashlib.sha256(generated_data).hexdigest(),
                            }
                        )
                        assets.append(
                            {
                                "slide": number,
                                "image": image_number,
                                **{key: value for key, value in image_entry.items() if key != "image_number"},
                            }
                        )
                    images.append(image_entry)

                slides.append({"slide": number, "text": text, "images": images})
    except BadZipFile as error:
        raise ValueError(f"Portfolio source is not a valid PPTX file: {source}") from error

    for stale_file in output.iterdir():
        if stale_file.is_file() and stale_file.name not in expected_files:
            stale_file.unlink()

    manifest: dict[str, Any] = {
        "source": str(source.relative_to(ROOT)).replace("\\", "/")
        if source.is_relative_to(ROOT)
        else str(source),
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "slide_count": len(slides),
        "asset_count": len(assets),
        "assets": assets,
        "slides": slides,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    args = parse_args()
    source = args.source.resolve()
    output = args.output.resolve()
    manifest = build_portfolio(source, output)
    print(
        f"Generated {manifest['asset_count']} assets from "
        f"{manifest['slide_count']} slides into {output.relative_to(ROOT)}"
    )


if __name__ == "__main__":
    main()
