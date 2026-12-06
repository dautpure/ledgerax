"""Template context for the contextual "Help" button in the top bar."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from ledgerax.helpcenter.content import help_for_view


def contextual_help(request: HttpRequest) -> dict[str, Any]:
    """Expose the help page that explains the current screen.

    Args:
        request: The current request.

    Returns:
        ``screen_help``: the :class:`~ledgerax.helpcenter.content.HelpPage`
        listing this screen's URL name, or None.
    """
    match = getattr(request, "resolver_match", None)
    if match is None or not getattr(request, "user", None) or not request.user.is_authenticated:
        return {"screen_help": None}
    return {"screen_help": help_for_view(match.view_name)}
