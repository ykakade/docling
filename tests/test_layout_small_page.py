# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

"""The layout model must get a readable image of a page that is small in points."""

from io import BytesIO
from types import SimpleNamespace

import pytest
from docling_core.types.doc import DocItemLabel
from PIL import Image, ImageDraw, ImageFont

from docling.datamodel.base_models import (
    ConfidenceReport,
    DocumentStream,
    InputFormat,
    Page,
    Size,
)
from docling.datamodel.pipeline_options import (
    LayoutObjectDetectionOptions,
    PdfPipelineOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.models.inference_engines.object_detection import (
    ObjectDetectionEngineOutput,
)
from docling.models.stages.layout.layout_object_detection_model import (
    LayoutObjectDetectionModel,
)


class _Backend:
    """Render a blank page of the given size at any scale."""

    def __init__(self, size: Size) -> None:
        self._size = size

    def is_valid(self) -> bool:
        return True

    def get_page_image(self, scale: float = 1.0, cropbox=None) -> Image.Image:
        return Image.new(
            "RGB",
            (
                max(1, round(self._size.width * scale)),
                max(1, round(self._size.height * scale)),
            ),
        )


class _LowerRightEngine:
    """Detect one text box that fills the lower right quarter of each image."""

    def __init__(self) -> None:
        self.image_sizes: list[tuple[int, int]] = []

    def get_label_mapping(self) -> dict[int, str]:
        return {0: "text"}

    def predict_batch(self, input_batch) -> list[ObjectDetectionEngineOutput]:
        outputs = []
        for item in input_batch:
            width, height = item.image.size
            self.image_sizes.append((width, height))
            outputs.append(
                ObjectDetectionEngineOutput(
                    label_ids=[0],
                    scores=[0.9],
                    bboxes=[[width / 2, height / 2, width, height]],
                )
            )
        return outputs


@pytest.mark.parametrize(
    ("page_size", "image_size"),
    [
        # The long side is below 640 pt: render it at 640 px.
        ((234, 386), (388, 640)),
        ((386, 234), (640, 388)),
        ((1, 1), (640, 640)),
        # The page is large enough: keep 72 DPI.
        ((640, 480), (640, 480)),
        ((595, 842), (595, 842)),
        ((100, 1000), (100, 1000)),
    ],
)
def test_layout_image_size_and_box_coordinates(page_size, image_size):
    size = Size(width=page_size[0], height=page_size[1])
    page = Page(page_no=1, size=size)
    page._backend = _Backend(size)  # ty: ignore[invalid-assignment]

    model = LayoutObjectDetectionModel.__new__(LayoutObjectDetectionModel)
    model.engine = engine = _LowerRightEngine()
    model._label_map = model._build_label_map()
    model._unmapped_label_ids = set()

    conv_res = SimpleNamespace(confidence=ConfidenceReport(), timings={})
    [prediction] = model.predict_layout(conv_res, [page])

    assert engine.image_sizes == [image_size]
    # The boxes stay in page points, whatever the scale of the image.
    [cluster] = prediction.clusters
    assert cluster.bbox.as_tuple() == pytest.approx(
        (size.width / 2, size.height / 2, size.width, size.height)
    )


def _scanned_text_page(dpi: int) -> BytesIO:
    """Return a PDF with one 975 x 1607 px page of text, placed at the given DPI."""
    font = ImageFont.load_default(20)
    image = Image.new("L", (975, 1607), 255)
    draw = ImageDraw.Draw(image)
    words = (
        "The pileus is convex to plane, the surface dry and finely fibrillose, "
        "the margin incurved when young."
    ).split()
    for y in range(60, 1540, 27):
        line = ""
        while draw.textlength(line + words[0], font=font) < 855:
            line += words[0] + " "
            words = words[1:] + words[:1]
        draw.text((60, y), line, font=font, fill=0)
    stream = BytesIO()
    image.save(stream, "PDF", resolution=dpi)
    stream.seek(0)
    return stream


@pytest.mark.parametrize(
    "dpi",
    [
        300,  # 234 x 386 pt, smaller than the printed page (issue #5891)
        160,  # 439 x 723 pt, the size of the printed page
    ],
)
def test_text_page_is_not_a_picture_on_an_undersized_page(dpi):
    options = PdfPipelineOptions(
        do_ocr=False,
        do_table_structure=False,
        # Without OCR the scan has no text cells, and its clusters are empty.
        layout_options=LayoutObjectDetectionOptions(keep_empty_clusters=True),
    )
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )

    result = converter.convert(
        DocumentStream(name="scan.pdf", stream=_scanned_text_page(dpi))
    )

    [page] = result.pages
    assert page.predictions.layout is not None
    labels = {cluster.label for cluster in page.predictions.layout.clusters}
    assert DocItemLabel.TEXT in labels
    assert DocItemLabel.PICTURE not in labels
