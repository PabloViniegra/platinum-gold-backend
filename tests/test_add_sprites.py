from typing import Any

from scripts.add_sprites import apply_sprites, parse_sprites

CSS = (
    '.reb-itm-new{background:url("../images/repentance-rebirth-items.png") '
    "no-repeat top left;width:50px;height:50px}"
    ".reb-itm-new.re-itm263{background-position:-19950px 0;width:38px}"
    '.rep-item{background:url("../images/repentance-items2.png") no-repeat}'
    ".rep-item.rep553{background-position:0 0;width:52px}"
)
HTML = """
<li class="textbox"><a><div class="item reb-itm-new re-itm263"></div>
<span><p class="item-title">Clear Rune</p><p class="r-itemid">ItemID: 263</p></span>
</a></li>
<li class="textbox"><a><div class="item rep-item rep553"></div>
<span><p class="r-itemid">ItemID: 553</p></span></a></li>
<li class="textbox"><a><div class="item rep-item rep577"></div>
<span><p class="r-itemid">ItemID: 577</p></span></a></li>
"""


def test_parse_sprites_reads_position_and_size_per_sheet() -> None:
    assert parse_sprites(HTML, CSS) == {
        ("repentance-rebirth-items.png", 263): {
            "x": 19950,
            "y": 0,
            "width": 38,
            "height": 50,
        },
        ("repentance-items2.png", 553): {"x": 0, "y": 0, "width": 52, "height": 50},
    }


def test_apply_sprites_matches_sheet_and_game_id() -> None:
    snapshot: dict[str, Any] = {
        "items": [
            {
                "gameId": 263,
                "imageUrl": "https://tboi.com/images/repentance-rebirth-items.png",
            },
            {
                "gameId": 263,
                "imageUrl": "https://tboi.com/images/repentance-items2.png",
            },
            {
                "gameId": 577,
                "imageUrl": "https://tboi.com/images/repentance-items2.png",
            },
        ]
    }

    missing = apply_sprites(snapshot, parse_sprites(HTML, CSS))

    assert snapshot["items"][0]["sprite"]["x"] == 19950
    assert "sprite" not in snapshot["items"][1]
    assert missing == [
        ("repentance-items2.png", 263),
        ("repentance-items2.png", 577),
    ]
