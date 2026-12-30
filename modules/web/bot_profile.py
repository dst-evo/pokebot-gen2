"""
Which profile's bot a change is meant for. The bots of all profiles usually share one address, so the one that
answers there may have been replaced since the sender last looked.
"""

from urllib.parse import quote, unquote

from aiohttp import web

from modules.web.request_checks import CHANGING_METHODS

PROFILE_HEADER = "X-Pokebot-Profile"


def profile_header(profile: str) -> dict[str, str]:
    return {PROFILE_HEADER: quote(profile)}


def is_meant_for_profile(request: web.Request, profile: str) -> bool:
    """Whether a changing request names this profile, or none. Reading is always fine, also to ask for the profile."""
    if request.method not in CHANGING_METHODS:
        return True
    expected = request.headers.get(PROFILE_HEADER)
    return expected is None or unquote(expected).casefold() == profile.casefold()
