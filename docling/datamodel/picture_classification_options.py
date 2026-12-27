# SPDX-FileCopyrightText: The Docling Contributors
# SPDX-License-Identifier: MIT

"""Options for picture classification stages."""

from __future__ import annotations

from typing import Annotated, ClassVar

from pydantic import BaseModel, Field

from docling.datamodel import stage_model_specs
from docling.datamodel.stage_model_specs import (
    ImageClassificationModelSpec,
    ImageClassificationStagePresetMixin,
)
from docling.models.inference_engines.image_classification.base import (
    ImageClassificationEngineOptionsMixin,
)


class DocumentPictureClassifierOptions(
    ImageClassificationStagePresetMixin,
    ImageClassificationEngineOptionsMixin,
    BaseModel,
):
    """Options for configuring the DocumentPictureClassifier stage."""

    kind: ClassVar[str] = "document_picture_classifier"

    # TODO: default should become False in a future release, and this field
    # may be removed entirely once docling-core drops the deprecated
    # `annotations` attribute from DoclingDocument items.
    _keep_deprecated_annotations: bool = True

    model_spec: ImageClassificationModelSpec = Field(
        default_factory=lambda: (
            stage_model_specs.IMAGE_CLASSIFICATION_DOCUMENT_FIGURE.model_spec.model_copy(
                deep=True
            )
        ),
        description="Image-classification model specification for picture classification.",
    )

    max_aspect_ratio: Annotated[
        float | None,
        Field(
            ge=1.0,
            description=(
                "Longest side to shortest side ratio up to which a picture is "
                "classified as a whole. The model resizes its input to a square, "
                "which distorts long pictures such as wide signatures. A picture "
                "above the ratio is classified in overlapping windows of this ratio, "
                "and the confidences of the windows are averaged. None classifies "
                "every picture as a whole."
            ),
        ),
    ] = 2.0

    @property
    def repo_id(self) -> str:
        return self.model_spec.get_repo_id(self.engine_options.engine_type)

    @property
    def revision(self) -> str:
        return self.model_spec.get_revision(self.engine_options.engine_type)

    @property
    def repo_cache_folder(self) -> str:
        return self.repo_id.replace("/", "--")


DocumentPictureClassifierOptions.register_preset(
    stage_model_specs.IMAGE_CLASSIFICATION_DOCUMENT_FIGURE
)
