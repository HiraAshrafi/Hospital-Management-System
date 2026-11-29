"""Hooks that shape the generated OpenAPI docs."""

APP_PREFIX = "/api/app/"


def mobile_only(endpoints, **kwargs):
    """Preprocessing hook: keep only the mobile app API (used by /api/docs/mobile/ and the Postman export)."""
    return [e for e in endpoints if e[0].startswith(APP_PREFIX)]


def tag_admin_endpoints(result, generator, request, public):
    """Postprocessing hook: group admin-panel endpoints under 'Admin · …' so they sit apart from 'App · …'."""
    for path, operations in result.get("paths", {}).items():
        if path.startswith(APP_PREFIX):
            continue
        for operation in operations.values():
            if isinstance(operation, dict) and "tags" in operation:
                operation["tags"] = [f"Admin · {tag.replace('-', ' ').capitalize()}" for tag in operation["tags"]]
    tags = result.get("tags", [])
    known = {t["name"] for t in tags}
    used = sorted({t for ops in result.get("paths", {}).values() for op in ops.values() if isinstance(op, dict) for t in op.get("tags", [])})
    result["tags"] = tags + [{"name": t} for t in used if t not in known]
    return result
