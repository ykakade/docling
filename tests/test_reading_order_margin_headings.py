# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

"""Section headings printed in the margin beside the table they introduce.

The rows of the two issue pages are the layout boxes captured from converting
the PDF attached to https://github.com/docling-project/docling/issues/6100.
"""

import itertools

import pytest
from docling_core.types.doc.base import CoordOrigin, Size
from docling_core.types.doc.labels import DocItemLabel

from docling.models.postprocessing.reading_order_rb import (
    PageElement,
    ReadingOrderPredictor,
    SeparatorElement,
)

PAGE_SIZE = Size(width=595.32, height=841.92)

ISSUE_PAGE_1 = [
    ("section_header", 60.4, 714.6, 119.7, 736.8, "Field description"),
    ("table", 139.6, 397.7, 530.6, 744.5, "Equipment record"),
    ("section_header", 60.4, 362.0, 101.9, 372.2, "Buttons"),
    ("table", 139.1, 227.2, 530.3, 380.3, "Record actions"),
    ("section_header", 57.0, 187.2, 191.4, 199.3, "2.4 Create a booking"),
    ("text", 60.4, 138.9, 528.7, 182.8, "When to use"),
]
ISSUE_PAGE_2 = [
    ("table", 139.5, 621.1, 530.4, 742.9, "Borrower ID"),
    ("section_header", 60.4, 586.3, 101.9, 596.5, "Buttons"),
    ("table", 137.2, 155.2, 528.1, 598.6, "Booking actions"),
]

Row = tuple[str, float, float, float, float, str]


def _elements(rows: list[Row]) -> list[PageElement]:
    return [
        PageElement(
            cid=cid,
            text=text,
            page_no=1,
            page_size=PAGE_SIZE,
            label=DocItemLabel(label),
            l=left,
            b=bottom,
            r=right,
            t=top,
            coord_origin=CoordOrigin.BOTTOMLEFT,
        )
        for cid, (label, left, bottom, right, top, text) in enumerate(rows)
    ]


def _order(
    elements: list[PageElement], separators: list[SeparatorElement] | None = None
) -> list[str]:
    ordered = ReadingOrderPredictor().predict_reading_order(
        page_elements=elements, page_separators=separators
    )
    return [element.text for element in ordered]


@pytest.mark.parametrize("rows", [ISSUE_PAGE_1, ISSUE_PAGE_2])
def test_margin_heading_is_read_right_before_its_table(rows: list[Row]) -> None:
    # The rows are written in the expected order. The input order must not matter.
    expected = [row[-1] for row in rows]
    for permutation in itertools.permutations(_elements(rows)):
        assert _order(list(permutation)) == expected


def test_margin_heading_accepts_top_left_boxes_and_keeps_its_geometry() -> None:
    elements = _elements(ISSUE_PAGE_1)
    top_left = [
        element.model_copy(
            update=element.to_top_left_origin(PAGE_SIZE.height).model_dump()
        )
        for element in elements
    ]

    ordered = ReadingOrderPredictor().predict_reading_order(page_elements=top_left)

    assert [element.text for element in ordered] == [row[-1] for row in ISSUE_PAGE_1]
    for element, row in zip(ordered, ISSUE_PAGE_1):
        assert element.as_tuple() == pytest.approx(row[1:5])


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param(
            [
                ("section_header", 60, 690, 150, 702, "left heading"),
                ("text", 60, 200, 285, 680, "left 1"),
                ("table", 310, 520, 535, 705, "right table"),
                ("text", 310, 200, 535, 500, "right 1"),
            ],
            id="column-text-under-the-heading",
        ),
        pytest.param(
            [
                ("text", 60, 520, 285, 700, "left 1"),
                ("section_header", 60, 490, 150, 502, "left heading"),
                ("text", 60, 200, 285, 480, "left 2"),
                ("text", 310, 520, 535, 700, "right 1"),
                ("table", 310, 300, 535, 505, "right table"),
                ("text", 310, 200, 535, 290, "right 2"),
            ],
            id="column-text-beside-the-table",
        ),
        pytest.param(
            [
                ("section_header", 60, 690, 150, 702, "left heading"),
                ("text", 60, 200, 285, 500, "left 1"),
                ("table", 310, 520, 535, 705, "right table"),
                ("text", 310, 200, 535, 500, "right 1"),
            ],
            id="column-text-below-the-table",
        ),
        pytest.param(
            [
                ("text", 60, 520, 285, 700, "left 1"),
                ("section_header", 60, 490, 150, 502, "left heading"),
                ("text", 310, 520, 535, 700, "right 1"),
                ("table", 310, 300, 535, 505, "right table"),
            ],
            id="heading-ends-its-column",
        ),
    ],
)
def test_heading_of_a_real_column_stays_in_its_column(rows: list[Row]) -> None:
    assert _order(_elements(rows)) == [row[-1] for row in rows]


def test_heading_across_a_vertical_rule_is_not_a_margin_heading() -> None:
    rows = [
        ("section_header", 60, 690, 120, 702, "left heading 1"),
        ("section_header", 60, 490, 120, 502, "left heading 2"),
        ("table", 140, 520, 535, 705, "right table 1"),
        ("table", 140, 300, 535, 505, "right table 2"),
    ]
    rule = SeparatorElement(
        cid=-1,
        page_no=1,
        page_size=PAGE_SIZE,
        orientation="vertical",
        l=130,
        r=130,
        b=280,
        t=720,
        coord_origin=CoordOrigin.BOTTOMLEFT,
    )

    assert _order(_elements(rows), [rule]) == [row[-1] for row in rows]


def test_margin_heading_centred_beside_its_table() -> None:
    rows = [
        ("table", 140, 600, 535, 740, "table 1"),
        ("section_header", 60, 440, 120, 452, "heading 2"),
        ("table", 140, 300, 535, 580, "table 2"),
    ]

    assert _order(_elements(rows)) == [row[-1] for row in rows]


def test_margin_heading_below_a_wide_horizontal_rule() -> None:
    rows = [
        ("section_header", 60, 690, 120, 702, "heading 1"),
        ("table", 140, 520, 535, 705, "table 1"),
        ("section_header", 60, 480, 120, 492, "heading 2"),
        ("table", 140, 300, 535, 495, "table 2"),
    ]
    rule = SeparatorElement(
        cid=-1,
        page_no=1,
        page_size=PAGE_SIZE,
        orientation="horizontal",
        l=60,
        r=535,
        b=508,
        t=508,
        coord_origin=CoordOrigin.BOTTOMLEFT,
    )

    assert _order(_elements(rows), [rule]) == [row[-1] for row in rows]
