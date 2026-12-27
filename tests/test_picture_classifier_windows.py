# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

"""Classification of pictures that are too long for the square model input."""

import pytest
from docling_core.types.doc import DoclingDocument, PictureItem
from PIL import Image

from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.base_models import ItemAndImageEnrichmentElement
from docling.datamodel.image_classification_engine_options import (
    TransformersImageClassificationEngineOptions,
)
from docling.datamodel.picture_classification_options import (
    DocumentPictureClassifierOptions,
)
from docling.models.inference_engines.image_classification import (
    BaseImageClassificationEngine,
    ImageClassificationEngineInput,
    ImageClassificationEngineOutput,
)
from docling.models.stages.picture_classifier import document_picture_classifier
from docling.models.stages.picture_classifier.document_picture_classifier import (
    DocumentPictureClassifier,
)

_LABELS = {0: "red", 1: "green", 2: "blue"}


class _ColorShareEngine(BaseImageClassificationEngine):
    """Scores each class with the share of its color, sorted like the real engines."""

    def initialize(self) -> None:
        self.batches: list[list[Image.Image]] = []

    def predict_batch(
        self, input_batch: list[ImageClassificationEngineInput]
    ) -> list[ImageClassificationEngineOutput]:
        self.batches.append([item.image for item in input_batch])
        outputs = []
        for item in input_batch:
            histogram = item.image.histogram()
            pixel_count = item.image.width * item.image.height
            shares = {
                label: histogram[256 * label + 255] / pixel_count for label in _LABELS
            }
            ranked = sorted(shares.items(), key=lambda entry: -entry[1])
            ranked = ranked[: self.options.top_k]
            outputs.append(
                ImageClassificationEngineOutput(
                    label_ids=[label for label, _ in ranked],
                    scores=[score for _, score in ranked],
                )
            )
        return outputs

    def get_label_mapping(self) -> dict[int, str]:
        return _LABELS


@pytest.fixture
def classify(monkeypatch):
    """Classify images, and give the predictions and the batches the engine got."""
    monkeypatch.setattr(
        document_picture_classifier,
        "create_image_classification_engine",
        lambda *, options, **_: _ColorShareEngine(options),
    )

    def run(images, top_k=None, **options):
        classifier = DocumentPictureClassifier(
            enabled=True,
            artifacts_path=None,
            options=DocumentPictureClassifierOptions.from_preset(
                "document_figure_classifier_v2",
                engine_options=TransformersImageClassificationEngineOptions(
                    top_k=top_k
                ),
                **options,
            ),
            accelerator_options=AcceleratorOptions(),
        )
        elements = [
            ItemAndImageEnrichmentElement(
                item=PictureItem(self_ref=f"#/pictures/{i}"), image=image
            )
            for i, image in enumerate(images)
        ]
        items = list(classifier(DoclingDocument(name="test"), elements))
        predictions = [
            [(p.class_name, p.confidence) for p in item.meta.classification.predictions]
            for item in items
        ]
        return predictions, classifier.engine.batches

    return run


def _stripes(*colors: str, size: int = 10, vertical: bool = False) -> Image.Image:
    """Squares of the given colors in a row, or in a column."""
    image = Image.new("RGB", (size * len(colors), size))
    for i, color in enumerate(colors):
        image.paste(Image.new("RGB", (size, size), color), (i * size, 0))
    return image.transpose(Image.Transpose.ROTATE_270) if vertical else image


@pytest.mark.parametrize("vertical", [False, True], ids=["wide", "tall"])
def test_long_picture_is_classified_in_overlapping_windows(classify, vertical):
    image = _stripes("red", "red", "blue", "lime", vertical=vertical)

    predictions, batches = classify([image])

    # Windows of two squares: red red, red blue, blue lime.
    windows = [window for batch in batches for window in batch]
    assert [window.size for window in windows] == [
        (10, 20) if vertical else (20, 10)
    ] * 3
    assert [name for name, _ in predictions[0]] == ["red", "blue", "green"]
    assert [score for _, score in predictions[0]] == pytest.approx(
        [1.5 / 3, 1 / 3, 0.5 / 3]
    )


def test_picture_within_the_ratio_is_classified_as_a_whole(classify):
    image = _stripes("red", "lime")

    _, batches = classify([image])

    assert [window.size for batch in batches for window in batch] == [image.size]


def test_no_maximum_ratio_classifies_every_picture_as_a_whole(classify):
    image = _stripes("red", "red", "blue", "lime")

    _, batches = classify([image], max_aspect_ratio=None)

    assert [window.size for batch in batches for window in batch] == [image.size]


def test_pictures_of_one_batch_keep_their_own_predictions(classify):
    images = [
        _stripes("red"),
        _stripes(*["blue"] * 6),
        _stripes("lime", "lime"),
        _stripes(*["red"] * 5, vertical=True),
    ]

    predictions, _ = classify(images)

    assert [ranked[0] for ranked in predictions] == [
        ("red", 1.0),
        ("blue", 1.0),
        ("green", 1.0),
        ("red", 1.0),
    ]


def test_top_k_is_applied_to_the_average_of_the_windows(classify):
    """A class that is second in each window can be first in the picture."""
    # Two windows at 1:1: lime 60% and blue 40%, then red 60% and blue 40%.
    image = Image.new("RGB", (10, 10), "blue")
    image.paste("lime", (0, 0, 10, 6))
    other = Image.new("RGB", (10, 10), "blue")
    other.paste("red", (0, 0, 10, 6))
    picture = Image.new("RGB", (20, 10))
    picture.paste(image, (0, 0))
    picture.paste(other, (10, 0))

    # The window in the middle holds half of each.
    predictions, _ = classify([picture], top_k=1, max_aspect_ratio=1.0)

    assert predictions == [[("blue", pytest.approx(0.4))]]


def test_extreme_ratio_does_not_drive_the_number_of_model_runs(classify):
    """A tiny file can hold a picture of 60000 x 1 pixels."""
    images = [Image.new("RGB", (60_000, 1), "red") for _ in range(3)]

    predictions, batches = classify(images)

    limit = document_picture_classifier._MAX_WINDOWS_PER_PICTURE
    assert sum(len(batch) for batch in batches) == 3 * limit
    # The windows are not sent to the engine in one oversized batch.
    batch_size = DocumentPictureClassifier.elements_batch_size
    assert max(len(batch) for batch in batches) <= batch_size
    assert [ranked[0] for ranked in predictions] == [("red", 1.0)] * 3
