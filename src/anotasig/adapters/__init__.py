"""Adaptadores de E/S; sus políticas no pertenecen al dominio."""

from .yaml_annotation_storage import YamlAnnotationStorage
from .yaml_marker_definition_templates import YamlMarkerDefinitionTemplateStorage

__all__ = ["YamlAnnotationStorage", "YamlMarkerDefinitionTemplateStorage"]
