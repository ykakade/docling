# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import List, Optional

import numpy as np
from docling_core.types.doc import (
    DoclingDocument,
    NodeItem,
    PictureClassificationClass,
    PictureClassificationData,
    PictureClassificationMetaField,
    PictureItem,
    PictureMeta,
)
from docling_core.types.doc.document import PictureClassificationPrediction
from PIL import Image

from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.base_models import ItemAndImageEnrichmentElement
from docling.datamodel.picture_classification_options import (
    DocumentPictureClassifierOptions,
)
from docling.datamodel.progress import EnrichmentStep
from docling.models.base_model import BaseItemAndImageEnrichmentModel
from docling.models.inference_engines.image_classification import (
    BaseImageClassificationEngine,
    ImageClassificationEngineInput,
    ImageClassificationEngineOutput,
    create_image_classification_engine,
)
from docling.models.utils.hf_model_download import HuggingFaceModelDownloadMixin
from docling.utils.image_utils import split_into_windows, to_rgb

__all__ = [
    "DocumentPictureClassifier",
    "DocumentPictureClassifierOptions",  # Re-exported for backward compatibility
]

# A bound on the work for one picture, whatever its aspect ratio. With the default
# window ratio, windows that overlap by half cover a picture of up to 17:1.
_MAX_WINDOWS_PER_PICTURE = 16


class DocumentPictureClassifier(
    BaseItemAndImageEnrichmentModel, HuggingFaceModelDownloadMixin
):
    """
    A model for classifying pictures in documents.

    This class enriches document pictures with predicted classifications
    based on a predefined set of classes.

    Attributes
    ----------
    enabled : bool
        Whether the classifier is enabled for use.
    options : DocumentPictureClassifierOptions
        Configuration options for the classifier.
    document_picture_classifier : DocumentPictureClassifierPredictor
        The underlying prediction model, loaded if the classifier is enabled.

    Methods
    -------
    __init__(enabled, artifacts_path, options, accelerator_options)
        Initializes the classifier with specified configurations.
    is_processable(doc, element)
        Checks if the given element can be processed by the classifier.
    __call__(doc, element_batch)
        Processes a batch of elements and adds classification annotations.
    """

    progress_step = EnrichmentStep.PICTURE_CLASSIFICATION
    images_scale = 2

    def __init__(
        self,
        enabled: bool,
        artifacts_path: Optional[Path],
        options: DocumentPictureClassifierOptions,
        accelerator_options: AcceleratorOptions,
        enable_remote_services: bool = False,
    ):
        """
        Initializes the DocumentPictureClassifier.

        Parameters
        ----------
        enabled : bool
            Indicates whether the classifier is enabled.
        artifacts_path : Optional[Union[Path, str]],
            Path to the directory containing model artifacts.
        options : DocumentPictureClassifierOptions
            Configuration options for the classifier.
        accelerator_options : AcceleratorOptions
            Options for configuring the device and parallelism.
        """
        self.enabled = enabled
        self.options = options
        self.engine: Optional[BaseImageClassificationEngine] = None
        self._classes: dict[int, str] = {}

        if self.enabled:
            self.engine = create_image_classification_engine(
                # The confidences of the windows of one picture are averaged, which
                # needs the scores of all classes. `top_k` is applied afterwards.
                options=self.options.engine_options.model_copy(update={"top_k": None}),
                model_spec=self.options.model_spec,
                artifacts_path=artifacts_path,
                enable_remote_services=enable_remote_services,
                accelerator_options=accelerator_options,
            )
            self.engine.initialize()
            self._classes = self.engine.get_label_mapping()

    def is_processable(self, doc: DoclingDocument, element: NodeItem) -> bool:
        """
        Determines if the given element can be processed by the classifier.

        Parameters
        ----------
        doc : DoclingDocument
            The document containing the element.
        element : NodeItem
            The element to be checked.

        Returns
        -------
        bool
            True if the element is a PictureItem and processing is enabled; False otherwise.
        """
        return (
            self.enabled
            and isinstance(element, PictureItem)
            and (element.meta is None or element.meta.classification is None)
        )

    def __call__(
        self,
        doc: DoclingDocument,
        element_batch: Iterable[ItemAndImageEnrichmentElement],
    ) -> Iterable[NodeItem]:
        """
        Processes a batch of elements and enriches them with classification predictions.

        Parameters
        ----------
        doc : DoclingDocument
            The document containing the elements to be processed.
        element_batch : Iterable[ItemAndImageEnrichmentElement]
            A batch of pictures to classify.

        Returns
        -------
        Iterable[NodeItem]
            An iterable of NodeItem objects after processing. The field
            'data.classification' is added containing the classification for each picture.
        """
        if not self.enabled:
            for element in element_batch:
                yield element.item
            return

        if self.engine is None:
            raise RuntimeError("Picture classifier engine is not initialized.")

        images: List[Image.Image] = []
        elements: List[PictureItem] = []
        for i, el in enumerate(element_batch):
            assert isinstance(el.item, PictureItem)
            elements.append(el.item)

            raw_image = el.image
            if isinstance(raw_image, Image.Image):
                raw_image = to_rgb(raw_image)
            elif isinstance(raw_image, np.ndarray):
                raw_image = to_rgb(Image.fromarray(raw_image))
            else:
                raise TypeError(
                    "Supported input formats are PIL.Image.Image or numpy.ndarray."
                )
            images.append(raw_image)

        for item, output in zip(elements, self._classify(self.engine, images)):
            predicted_classes = [
                PictureClassificationClass(
                    class_name=self._classes[label_id],
                    confidence=score,
                )
                for label_id, score in zip(output.label_ids, output.scores)
            ]

            # FIXME: annotations is deprecated, remove once all consumers use meta.classification
            if self.options._keep_deprecated_annotations:
                item.annotations.append(
                    PictureClassificationData(
                        provenance="DocumentPictureClassifier",
                        predicted_classes=predicted_classes,
                    )
                )

            # Store classification in the new meta field
            predictions = [
                PictureClassificationPrediction(
                    class_name=pred.class_name,
                    confidence=pred.confidence,
                    created_by="DocumentPictureClassifier",
                )
                for pred in predicted_classes
            ]
            classification_data = PictureClassificationMetaField(
                predictions=predictions,
            )

            if item.meta is not None and isinstance(item.meta, PictureMeta):
                item.meta.classification = classification_data
            else:
                item.meta = PictureMeta(classification=classification_data)

            yield item

    def _classify(
        self, engine: BaseImageClassificationEngine, images: Sequence[Image.Image]
    ) -> list[ImageClassificationEngineOutput]:
        """Classify each image, in windows where it is too long for the model."""
        max_aspect_ratio = self.options.max_aspect_ratio
        windows_per_image = [
            [image]
            if max_aspect_ratio is None
            else split_into_windows(image, max_aspect_ratio, _MAX_WINDOWS_PER_PICTURE)
            for image in images
        ]

        # The windows can outnumber the pictures, so keep to the batch size.
        inputs = [
            ImageClassificationEngineInput(image=window)
            for windows in windows_per_image
            for window in windows
        ]
        outputs: list[ImageClassificationEngineOutput] = []
        for start in range(0, len(inputs), self.elements_batch_size):
            batch = inputs[start : start + self.elements_batch_size]
            outputs.extend(engine.predict_batch(batch))

        window_outputs = iter(outputs)
        return [
            self._average([next(window_outputs) for _ in windows])
            for windows in windows_per_image
        ]

    def _average(
        self, outputs: Sequence[ImageClassificationEngineOutput]
    ) -> ImageClassificationEngineOutput:
        """Average the confidences of the windows of one picture."""
        totals: defaultdict[int, float] = defaultdict(float)
        for output in outputs:
            for label_id, score in zip(output.label_ids, output.scores):
                totals[label_id] += score

        # The sort is stable, so equal scores keep the order of the engine.
        ranked = sorted(totals.items(), key=lambda entry: entry[1], reverse=True)
        ranked = ranked[: self.options.engine_options.top_k]
        return ImageClassificationEngineOutput(
            label_ids=[label_id for label_id, _ in ranked],
            scores=[total / len(outputs) for _, total in ranked],
        )
