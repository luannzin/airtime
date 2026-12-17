"""Offline checks for the update-merge rules. Run: uv run test_server.py"""

from mcp.server.mcpserver.exceptions import ToolError

from server import _merge, _status_body

# Kept fields survive, read-only fields drop, None means "leave as is".
assert _merge({"title": "A", "tags": ["x"], "publishedAt": "t"}, ("title", "tags"), {"title": "B", "tags": None}) \
    == {"title": "B", "tags": ["x"]}

scheduled = {"privacyStatus": "private", "publishAt": "2027-01-01T00:00:00Z", "embeddable": True, "uploadStatus": "processed"}
# Going public cancels the schedule and keeps embeddable (the API would reset it if omitted).
assert _status_body(scheduled, {"privacyStatus": "public"}) == {"privacyStatus": "public", "embeddable": True}
# Rescheduling a private video keeps it private.
assert _status_body(scheduled, {"publishAt": "2027-02-01T00:00:00Z"})["publishAt"] == "2027-02-01T00:00:00Z"
# A schedule on a public video is refused.
try:
    _status_body(scheduled, {"privacyStatus": "public", "publishAt": "2027-02-01T00:00:00Z"})
    raise AssertionError("expected ToolError")
except ToolError:
    pass
print("ok")
