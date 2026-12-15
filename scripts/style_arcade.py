"""Soften maze walls and keep contribution cells visible after Pac-Man passes."""

from pathlib import Path
import argparse
import xml.etree.ElementTree as ET


PALETTES = {
    "": ("#ebedf0", {
        "#9be9a8": ("#8cd99a", "#b6dabc"),
        "#40c463": ("#36b459", "#8ac99a"),
        "#30a14e": ("#258845", "#6db682"),
        "#216e39": ("#14642e", "#4c9b67"),
    }),
    "-dark": ("#161b22", {
        "#0e4429": ("#23623a", "#1c442d"),
        "#006d32": ("#288447", "#205737"),
        "#26a641": ("#36b653", "#256a3c"),
        "#39d353": ("#57e275", "#2c8748"),
    }),
}

ET.register_namespace("", "http://www.w3.org/2000/svg")
SVG = "{http://www.w3.org/2000/svg}"


def style(source, destination, suffix):
    inactive, palette = PALETTES[suffix]
    tree = ET.parse(source)
    root = tree.getroot()
    if root.tag != f"{SVG}svg" or root.find(f"{SVG}path[@id='pacman']") is None:
        raise ValueError(f"Unexpected Pac-Man output in {source}")

    for rect in root.findall(f"{SVG}rect"):
        element_id = rect.get("id", "")
        if element_id.startswith(("wh-", "wv-")):
            rect.set("opacity", "0.33")
        if not element_id.startswith("c-"):
            continue
        animation = rect.find(f"{SVG}animate[@attributeName='fill']")
        if animation is None:
            continue
        values = animation.attrib["values"].split(";")
        colors = palette.get(values[0])
        if colors:
            active, eaten = colors
            rect.set("fill", active)
            animation.set("values", ";".join(
                eaten if color == inactive else active if color == values[0] else color
                for color in values
            ))

    tree.write(destination, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source_dir", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    for suffix in PALETTES:
        filename = f"pacman-contribution-graph{suffix}.svg"
        style(args.source_dir / filename, args.output_dir / filename, suffix)
