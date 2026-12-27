# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

import math
import random
import warnings
from pathlib import Path

import pytest
from docling_core.types.doc import (
    DoclingDocument,
    PictureClassificationData,
    PictureClassificationMetaField,
    PictureItem,
)
from PIL import Image, ImageDraw

from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.base_models import InputFormat, ItemAndImageEnrichmentElement
from docling.datamodel.document import ConversionResult
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.models.stages.picture_classifier.document_picture_classifier import (
    DocumentPictureClassifier,
)
from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline

pytestmark = pytest.mark.ml_pdf_model


def get_converter():
    pipeline_options = PdfPipelineOptions()
    pipeline_options.generate_page_images = True

    pipeline_options.do_ocr = False
    pipeline_options.do_table_structure = False
    pipeline_options.do_code_enrichment = False
    pipeline_options.do_formula_enrichment = False
    pipeline_options.generate_picture_images = False
    pipeline_options.generate_page_images = False
    pipeline_options.do_picture_classification = True
    pipeline_options.images_scale = 2

    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(
                pipeline_cls=StandardPdfPipeline,
                pipeline_options=pipeline_options,
            )
        }
    )

    return converter


def test_picture_classifier():
    pdf_path = Path("tests/data/pdf/sources/picture_classification.pdf")
    converter = get_converter()

    print(f"converting {pdf_path}")

    doc_result: ConversionResult = converter.convert(pdf_path)

    results = doc_result.document.pictures

    assert len(results) == 2

    # Test first picture (bar chart)
    res = results[0]

    # Test old format (.annotations) - expect DeprecationWarning
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        assert len(res.annotations) == 1
        # Verify that a DeprecationWarning was raised
        assert len(w) == 1
        assert issubclass(w[0].category, DeprecationWarning)
        assert "annotations" in str(w[0].message).lower()

    # Now silence the deprecation warnings for the rest of the test
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", category=DeprecationWarning, message=".*annotations.*"
        )

        assert isinstance(res.annotations[0], PictureClassificationData)
        classification_data = res.annotations[0]
        assert classification_data.provenance == "DocumentPictureClassifier"
        assert len(classification_data.predicted_classes) == 26, (
            "Number of predicted classes is not equal to 26"
        )
        confidences = [
            pred.confidence for pred in classification_data.predicted_classes
        ]
        assert confidences == sorted(confidences, reverse=True), (
            "Predictions are not sorted in descending order of confidence"
        )
        assert classification_data.predicted_classes[0].class_name == "bar_chart", (
            "The prediction is wrong for the bar chart image."
        )

        # Test new format (.meta.classification)
        assert res.meta is not None, "Picture meta should not be None"
        assert res.meta.classification is not None, (
            "Classification meta should not be None"
        )
        assert isinstance(res.meta.classification, PictureClassificationMetaField)
        meta_classification = res.meta.classification
        assert len(meta_classification.predictions) == 26, (
            "Number of predictions in meta is not equal to 26"
        )
        meta_confidences = [pred.confidence for pred in meta_classification.predictions]
        assert meta_confidences == sorted(meta_confidences, reverse=True), (
            "Meta predictions are not sorted in descending order of confidence"
        )
        assert meta_classification.predictions[0].class_name == "bar_chart", (
            "The meta prediction is wrong for the bar chart image."
        )
        assert (
            meta_classification.predictions[0].created_by == "DocumentPictureClassifier"
        ), "The created_by field should be DocumentPictureClassifier"

        # Test second picture (map)
        res = results[1]

        # Test old format (.annotations)
        assert len(res.annotations) == 1
        assert isinstance(res.annotations[0], PictureClassificationData)
        classification_data = res.annotations[0]
        assert classification_data.provenance == "DocumentPictureClassifier"
        assert len(classification_data.predicted_classes) == 26, (
            "Number of predicted classes is not equal to 26"
        )
        confidences = [
            pred.confidence for pred in classification_data.predicted_classes
        ]
        assert confidences == sorted(confidences, reverse=True), (
            "Predictions are not sorted in descending order of confidence"
        )
        assert (
            classification_data.predicted_classes[0].class_name == "geographical_map"
        ), "The prediction is wrong for the map image."

        # Test new format (.meta.classification)
        assert res.meta is not None, "Picture meta should not be None"
        assert res.meta.classification is not None, (
            "Classification meta should not be None"
        )
        assert isinstance(res.meta.classification, PictureClassificationMetaField)
        meta_classification = res.meta.classification
        assert len(meta_classification.predictions) == 26, (
            "Number of predictions in meta is not equal to 26"
        )
        meta_confidences = [pred.confidence for pred in meta_classification.predictions]
        assert meta_confidences == sorted(meta_confidences, reverse=True), (
            "Meta predictions are not sorted in descending order of confidence"
        )
        assert meta_classification.predictions[0].class_name == "geographical_map", (
            "The meta prediction is wrong for the map image."
        )
        assert (
            meta_classification.predictions[0].created_by == "DocumentPictureClassifier"
        ), "The created_by field should be DocumentPictureClassifier"


def _signature(aspect_ratio: int, height: int = 64) -> Image.Image:
    """Draw a looping pen stroke. A larger ratio gives a longer name, not a stretched one."""
    letter_heights = random.Random(3)
    image = Image.new("RGB", (aspect_ratio * height, height), "white")
    points = []
    x, amplitude, phase = 0.15 * height, 0.4, 0.0
    while x < image.width - 0.15 * height:
        if phase >= 2 * math.pi:
            phase -= 2 * math.pi
            amplitude = letter_heights.choice((0.1, 0.15, 0.2, 0.4))
        points.append(
            (
                x - 0.12 * height * math.sin(phase),
                height * (0.5 - amplitude * math.cos(phase)),
            )
        )
        x += 0.012 * height
        phase += 0.22
    ImageDraw.Draw(image).line(points, fill=(20, 20, 60), width=2, joint="curve")
    return image


def test_wide_signature_is_classified_like_a_narrow_one():
    classifier = DocumentPictureClassifier(
        enabled=True,
        artifacts_path=None,
        options=PdfPipelineOptions().picture_classification_options,
        accelerator_options=AcceleratorOptions(),
    )
    signature = _signature(aspect_ratio=6)
    images = [
        _signature(aspect_ratio=2),
        signature,
        signature.transpose(Image.Transpose.ROTATE_90),
    ]
    elements = [
        ItemAndImageEnrichmentElement(
            item=PictureItem(self_ref=f"#/pictures/{i}"), image=image
        )
        for i, image in enumerate(images)
    ]

    items = list(classifier(DoclingDocument(name="test"), elements))

    assert [item.meta.classification.predictions[0].class_name for item in items] == [
        "signature"
    ] * 3
