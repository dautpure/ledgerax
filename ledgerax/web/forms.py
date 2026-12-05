"""Form helpers that apply the design system's input classes."""

from __future__ import annotations

from typing import Any

from django import forms


class StyledFormMixin:
    """Give every widget the ``input`` class (checkboxes get ``checkbox``)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for field in self.fields.values():  # type: ignore[attr-defined]
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "checkbox")
            elif isinstance(widget, forms.Textarea):
                widget.attrs.setdefault("class", "input h-auto py-2")
                widget.attrs.setdefault("rows", 3)
            else:
                widget.attrs.setdefault("class", "input")


class DateInput(forms.DateInput):
    """A native date picker that submits ISO dates."""

    input_type = "date"

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("format", "%Y-%m-%d")
        super().__init__(**kwargs)
