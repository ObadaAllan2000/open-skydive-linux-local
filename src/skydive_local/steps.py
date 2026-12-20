"""The small, closed action vocabulary every command is reduced to.

Rules, the local planner and the vision fallback all produce `Step`s; the
executor knows only these kinds. Nothing else (no shell, no file deletion API)
can be expressed, so a model's output can never widen what the assistant does.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

KINDS = {
    "open_app",  # target: app name                -> launch, or focus if already open
    "switch_window",  # target: window/app name     -> focus it (open the app if none)
    "close_window",  # target: '' = target window
    "minimize_window",
    "maximize_window",
    "scroll",  # direction: up|down|left|right|top|bottom, amount: wheel clicks
    "key",  # keys: 'ctrl+c', 'Return', 'alt+Left' ...
    "type",  # text: typed exactly as given (Arabic included)
    "click",  # target: visible element name/description; button: left|right|double
    "open_path",  # target: a user folder key (downloads, documents...) or absolute path
    "open_url",  # text: http(s) URL, opened in the default browser
    "search_web",  # text: query, opened in the default browser
    "volume",  # direction: up|down|mute|unmute
    "describe_screen",  # read-only: ask the vision model what is on screen
    "wait",  # amount: milliseconds
    "tell_time",  # read-only: answer with the local date and time
    "switch_tab",  # target: site/page name -> the browser tab whose title has it
    "close_other_tabs",  # target: the tab to keep ('' = the current one); closes the others in that window
}


@dataclass
class Step:
    kind: str
    target: str = ""
    text: str = ""
    keys: str = ""
    direction: str = ""
    amount: int = 0
    button: str = "left"
    source: str = "rules"  # rules | planner
    note: str = ""  # filled by safety/executor: why it needs confirmation, etc.
    extra: dict = field(default_factory=dict)

    def describe(self) -> str:
        return self._describe().replace("“", "“\u2068").replace("”", "\u2069”")

    def _describe(self) -> str:
        k = self.kind
        if k == "open_app":
            return f"Open app “{self.target}”"
        if k == "switch_window":
            return f"Switch to “{self.target}”"
        if k == "close_window":
            return f"Close window{(' “' + self.target + '”') if self.target else ''}"
        if k == "minimize_window":
            return "Minimize window"
        if k == "maximize_window":
            return "Maximize window"
        if k == "scroll":
            return f"Scroll {self.direction}" + (f" ×{self.amount}" if self.amount and self.direction not in ("top", "bottom") else "")
        if k == "key":
            return f"Press {self.keys}"
        if k == "type":
            shown = self.text if len(self.text) <= 60 else self.text[:57] + "…"
            return f"Type “{shown}”"
        if k == "click":
            how = {"left": "Click", "right": "Right-click", "double": "Double-click"}.get(self.button, "Click")
            return f"{how} “{self.target}”"
        if k == "open_path":
            return f"Open folder {self.target}"
        if k == "open_url":
            return f"Open {self.text}"
        if k == "search_web":
            return f"Search the web for “{self.text}”"
        if k == "volume":
            return f"Volume {self.direction}"
        if k == "describe_screen":
            return "Describe the screen (vision model)"
        if k == "wait":
            return f"Wait {self.amount} ms"
        if k == "tell_time":
            return "Tell the time and date"
        if k == "switch_tab":
            return f"Go to the “{self.target}” tab"
        if k == "close_other_tabs":
            return f"Close all tabs except “{self.target}”" if self.target else "Close the other tabs"
        return k

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: v for k, v in d.items() if v not in ("", 0, None, {}) or k == "kind"}


class PlanError(ValueError):
    """The command could not be turned into steps; the message is for the user."""
