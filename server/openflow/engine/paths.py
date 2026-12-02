"""Gate field paths: dot-separated segments rooted at a submission's data object."""


def parse_path(path: str) -> tuple[str, ...]:
    """Split a dotted path into segments; empty paths and empty segments are rejected."""
    segments = tuple(path.split("."))
    # "a..b", ".a", "a." and "" all produce an empty segment
    if any(segment == "" for segment in segments):
        raise ValueError(f"Invalid path '{path}': empty segment")
    return segments
