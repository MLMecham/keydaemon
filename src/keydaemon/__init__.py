"""
keydaemon — background daemon for keyboard/mouse automation.

Public API:
    macro()           → MacroBuilder (fluent builder)
    preset(name)      → MacroBuilder (pre-configured)
    load(name)        → MacroBuilder (from TOML file)
    stop_all()        → None
"""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("keydaemon")
except PackageNotFoundError:
    __version__ = "0.0.0"

from keydaemon.builder import MacroBuilder
from keydaemon.errors import MacroError
from keydaemon.profile import stop_all

__all__ = ["macro", "preset", "load", "stop_all", "__version__", "MacroBuilder", "MacroError"]


def macro() -> MacroBuilder:
    """Return a new empty MacroBuilder."""
    return MacroBuilder()


def preset(name: str) -> MacroBuilder:
    """
    Load a named built-in preset and return its pre-configured MacroBuilder.

    See keydaemon.presets.available() for the names.

    Raises:
        ImportError: if no preset with that name exists.
    """
    import importlib
    try:
        mod = importlib.import_module(f"keydaemon.presets.{name}")
    except ModuleNotFoundError:
        from keydaemon.presets import available
        raise ImportError(
            f"No preset named {name!r}. Available: {', '.join(available())}"
        ) from None
    return mod.build()


def load(name: str) -> MacroBuilder:
    """
    Load a macro or profile from a TOML file in the keydaemon data directory.

    For profiles, returns a builder whose .run() starts all listed macros.
    """
    from keydaemon.loader import is_profile, load_macro, load_references

    if is_profile(name):
        return _ProfileBuilder(name)

    lm = load_macro(name)
    b = MacroBuilder()
    b._actions, b._checks = load_references(name)
    b._interval = lm.interval
    b._repeat_times = lm.repeat_times
    b._jitter = lm.jitter
    b._exit_key = lm.exit_key
    b._hotkey = lm.hotkey or None
    b._hotkey_mode = lm.hotkey_mode
    b._expansions = dict(lm.expansions)
    if lm.expand_pattern and lm.expand_replace:
        b._expansions[lm.expand_pattern] = lm.expand_replace
    else:
        b._expand_pattern = lm.expand_pattern or None
    return b


class _ProfileBuilder(MacroBuilder):
    """Internal: starts multiple macros concurrently on .run()."""

    def __init__(self, profile_name: str) -> None:
        super().__init__()
        self._profile_name = profile_name

    def run(self):  # type: ignore[override]
        """Start every macro in the profile and return it. End a script with .run().join()."""
        from keydaemon.profile import build_profile

        p, _ = build_profile(self._profile_name)
        p.start()
        return p
