import argparse
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

type SpriteKey = tuple[str, int]
type Sprite = dict[str, int]

DEFAULT_SIZE = "50px"
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
SHEET_URL = re.compile(r'url\("?[^")]*/([\w-]+\.png)"?\)')
ITEM_ID = re.compile(r"ItemID:\s*(\d+)")


def parse_declarations(body: str) -> dict[str, str]:
    pairs = (part.split(":", 1) for part in body.split(";") if ":" in part)
    return {key.strip(): value.strip() for key, value in pairs}


def pixels(value: str) -> int:
    return round(float(value.removesuffix("px")))


class ItemClassParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[int, list[str]]] = []
        self._classes: list[str] | None = None
        self._in_item_id = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        if tag == "div" and "item" in classes:
            self._classes = classes
        if tag == "p" and "r-itemid" in classes:
            self._in_item_id = True

    def handle_data(self, data: str) -> None:
        if not self._in_item_id or self._classes is None:
            return
        self._in_item_id = False
        match = ITEM_ID.search(data)
        if match:
            self.items.append((int(match.group(1)), self._classes))


def parse_sprites(html: str, css: str) -> dict[SpriteKey, Sprite]:
    sheets: dict[str, tuple[str, dict[str, str]]] = {}
    rules: dict[tuple[str, str], dict[str, str]] = {}
    for selectors, body in RULE.findall(css):
        declarations = parse_declarations(body)
        sheet = SHEET_URL.search(declarations.get("background", ""))
        for selector in selectors.split(","):
            classes = selector.strip().removeprefix(".").split(".")
            if len(classes) == 1 and sheet:
                sheets[classes[0]] = (sheet.group(1), declarations)
            elif len(classes) == 2:
                rules.setdefault((classes[0], classes[1]), {}).update(declarations)

    parser = ItemClassParser()
    parser.feed(html)
    sprites: dict[SpriteKey, Sprite] = {}
    for game_id, classes in parser.items:
        for base in (name for name in classes if name in sheets):
            sheet, defaults = sheets[base]
            for name in classes:
                rule = rules.get((base, name), {})
                if "background-position" not in rule:
                    continue
                x, y = rule["background-position"].split()[:2]
                sprites[(sheet, game_id)] = {
                    "x": -pixels(x),
                    "y": -pixels(y),
                    "width": pixels(
                        rule.get("width", defaults.get("width", DEFAULT_SIZE))
                    ),
                    "height": pixels(
                        rule.get("height", defaults.get("height", DEFAULT_SIZE))
                    ),
                }
    return sprites


def apply_sprites(
    snapshot: dict[str, Any],
    sprites: dict[SpriteKey, Sprite],
) -> list[SpriteKey]:
    missing: list[SpriteKey] = []
    for item in snapshot["items"]:
        key = (item["imageUrl"].rsplit("/", 1)[-1], item["gameId"])
        if key in sprites:
            item["sprite"] = sprites[key]
        else:
            item.pop("sprite", None)
            missing.append(key)
    return missing


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Add spritesheet coordinates from saved Platinum God HTML and CSS",
    )
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--css", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    sprites = parse_sprites(
        args.html.read_text(encoding="utf-8"),
        args.css.read_text(encoding="utf-8"),
    )
    snapshot = json.loads(args.input.read_text(encoding="utf-8"))
    missing = apply_sprites(snapshot, sprites)
    args.output.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"{len(snapshot['items']) - len(missing)}/{len(snapshot['items'])} sprites")
    for sheet, game_id in missing:
        print(f"missing sprite: gameId {game_id} in {sheet}")


if __name__ == "__main__":
    main()
