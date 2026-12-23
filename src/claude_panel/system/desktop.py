"""Which desktop this is: the one place that decides it. Pure (no Qt), with the environment injectable."""

import os
from collections.abc import Mapping

KDE, GNOME, HYPRLAND, OTHER = "kde", "gnome", "hyprland", "other"
_LABELS = {KDE: "KDE Plasma", GNOME: "GNOME", HYPRLAND: "Hyprland", OTHER: ""}


def detect(env: Mapping[str, str] | None = None) -> str:
    """From the names in XDG_CURRENT_DESKTOP ("ubuntu:GNOME"); without a known one, KDE by KDE_FULL_SESSION and
    Hyprland by its signature. Plasma 5 counts as other: what we do on KDE needs Plasma 6."""
    env = os.environ if env is None else env
    names = (name.lower() for name in env.get("XDG_CURRENT_DESKTOP", "").split(":"))
    kind = next((name for name in names if name in (KDE, GNOME, HYPRLAND)), None)
    if kind is None and env.get("KDE_FULL_SESSION") == "true":
        kind = KDE
    if kind == KDE and env.get("KDE_SESSION_VERSION") == "5":
        return OTHER
    if kind:
        return kind
    return HYPRLAND if env.get("HYPRLAND_INSTANCE_SIGNATURE") else OTHER


def label(kind: str) -> str:
    """The name to show; empty for a desktop we do not know."""
    return _LABELS.get(kind, "")
