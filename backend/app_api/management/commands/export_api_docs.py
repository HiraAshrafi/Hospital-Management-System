"""
Write the API docs files for the mobile team, generated from the code so they never drift:

    docs/openapi.yaml                    every endpoint (admin + app)
    docs/openapi-mobile.yaml             mobile app endpoints only (/api/app/)
    docs/postman/Hospital-Management-Mobile-API.postman_collection.json

Run again after changing the API:  python hospital_management_system.py export_api_docs
"""
import json
import re
import uuid
from collections import OrderedDict
from pathlib import Path

import yaml
from django.conf import settings
from django.core.management.base import BaseCommand
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.settings import patched_settings

COLLECTION_NAME = "Hospital Management — Mobile App API"
TOKEN_SCRIPT = """// Save tokens from login / register / refresh so other requests can use them.
if (pm.response.code === 200 || pm.response.code === 201) {
    const body = pm.response.json();
    if (body.access) pm.collectionVariables.set("access_token", body.access);
    if (body.refresh) pm.collectionVariables.set("refresh_token", body.refresh);
}"""
RESET_TOKEN_SCRIPT = """if (pm.response.code === 200) {
    pm.collectionVariables.set("reset_token", pm.response.json().reset_token);
}"""
# Query examples that return real results around Dhaka.
QUERY_EXAMPLES = {"pickup_lat": "23.7577", "pickup_lng": "90.3897", "destination_lat": "23.7465", "destination_lng": "90.3760",
                  "lat": "23.8103", "lng": "90.4125", "radius_km": "10", "hospital": "1", "search": "cardio", "when": "upcoming"}
# Placeholders that make requests work in order inside Postman.
BODY_OVERRIDES = {
    "/api/app/auth/refresh/": {"refresh": "{{refresh_token}}"},
    "/api/app/auth/logout/": {"refresh": "{{refresh_token}}"},
    "/api/app/auth/reset-password/": {"reset_token": "{{reset_token}}", "new_password": "N3w-Str0ng-pass!"},
}


def generate(mobile):
    overrides = {"PREPROCESSING_HOOKS": ["app_api.schema.mobile_only"],
                 "TITLE": "Hospital Management System — Mobile App API"} if mobile else {}
    with patched_settings(overrides):
        return SchemaGenerator().get_schema(request=None, public=True)


def resolve(schema, node):
    while isinstance(node, dict) and "$ref" in node:
        node = schema["components"]["schemas"][node["$ref"].split("/")[-1]]
    return node


def example_value(schema, node, depth=0):
    node = resolve(schema, node or {})
    if depth > 4:
        return None
    if "example" in node:
        return node["example"]
    if "allOf" in node:
        return example_value(schema, node["allOf"][0], depth + 1)
    if "oneOf" in node:
        return example_value(schema, node["oneOf"][0], depth + 1)
    if "enum" in node:
        return next((v for v in node["enum"] if v not in ("", None)), "")
    kind, fmt = node.get("type"), node.get("format")
    if kind == "object" or "properties" in node:
        return {k: example_value(schema, v, depth + 1) for k, v in node.get("properties", {}).items() if not resolve(schema, v).get("readOnly")}
    if kind == "array":
        return [example_value(schema, node.get("items"), depth + 1)]
    if kind == "integer":
        return 1
    if kind == "number":
        return 0
    if kind == "boolean":
        return True
    return {"email": "user@example.com", "date": "2026-12-01", "time": "10:00", "date-time": "2026-12-01T10:00:00Z",
            "uri": "https://example.org", "decimal": "0.00", "password": "Str0ng-pass!"}.get(fmt, "string")


def build_collection(schema):
    folders = OrderedDict((t["name"], []) for t in schema.get("tags", []))
    for path, operations in schema["paths"].items():
        for method, op in operations.items():
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            rel = path[len("/api"):]  # {{base_url}} already ends with /api
            params = op.get("parameters", [])
            path_vars = [{"key": p["name"], "value": "1", "description": p.get("description", "")} for p in params if p["in"] == "path"]
            query = [{"key": p["name"], "value": QUERY_EXAMPLES.get(p["name"], str(example_value(schema, p.get("schema")))),
                      "description": p.get("description", ""), "disabled": not p.get("required", False)}
                     for p in params if p["in"] == "query"]
            raw_path = re.sub(r"\{(\w+)\}", r":\1", rel)
            request = {
                "method": method.upper(),
                "header": [{"key": "Accept", "value": "application/json"}],
                "url": {
                    "raw": "{{base_url}}" + raw_path + ("?" + "&".join(f"{q['key']}={q['value']}" for q in query if not q["disabled"]) if any(not q["disabled"] for q in query) else ""),
                    "host": ["{{base_url}}"],
                    "path": [s for s in raw_path.strip("/").split("/") if s] + [""],
                    "variable": path_vars,
                    "query": query,
                },
                "description": (op.get("description") or "").strip(),
            }
            content = (op.get("requestBody") or {}).get("content", {})
            if "application/json" in content:
                media = content["application/json"]
                examples = media.get("examples") or {}
                body = BODY_OVERRIDES.get(path)
                if body is None and examples:
                    body = next(iter(examples.values())).get("value")
                if body is None:
                    body = example_value(schema, media.get("schema"))
                request["header"].append({"key": "Content-Type", "value": "application/json"})
                request["body"] = {"mode": "raw", "raw": json.dumps(body, indent=2, ensure_ascii=False), "options": {"raw": {"language": "json"}}}
            # Endpoints with no security requirement (login, register, reset…) don't send the token.
            security = op.get("security")
            if not security or all(not requirement for requirement in security):
                request["auth"] = {"type": "noauth"}
            item = {"name": op.get("summary") or op.get("operationId"), "request": request}
            if path.endswith(("/auth/login/", "/auth/register/", "/auth/refresh/")):
                item["event"] = [{"listen": "test", "script": {"type": "text/javascript", "exec": TOKEN_SCRIPT.split("\n")}}]
            if path.endswith("/auth/verify-reset-code/"):
                item["event"] = [{"listen": "test", "script": {"type": "text/javascript", "exec": RESET_TOKEN_SCRIPT.split("\n")}}]
            folders.setdefault((op.get("tags") or ["Other"])[0], []).append(item)

    return {
        "info": {
            "_postman_id": str(uuid.uuid5(uuid.NAMESPACE_URL, COLLECTION_NAME)),
            "name": COLLECTION_NAME,
            "description": (
                "Generated from the Django API (export_api_docs). Set `base_url`, run **Login** (or Register): the tokens are "
                "saved to the collection and sent as `Authorization: Bearer {{access_token}}` automatically.\n\n"
                "Forgot password: run *send code*, read the code from the email (the dev server prints it in its console), "
                "put it in *verify code*, then *set new password* (uses the saved `reset_token`)."
            ),
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "{{access_token}}", "type": "string"}]},
        "variable": [
            {"key": "base_url", "value": "http://localhost:8000/api"},
            {"key": "access_token", "value": ""},
            {"key": "refresh_token", "value": ""},
            {"key": "reset_token", "value": ""},
        ],
        "item": [{"name": name.replace("App · ", ""), "item": items} for name, items in folders.items() if items],
    }


class Command(BaseCommand):
    help = "Export OpenAPI files and the mobile Postman collection into docs/."

    def add_arguments(self, parser):
        parser.add_argument("--out", default=str(Path(settings.BASE_DIR).parent / "docs"), help="Output folder (default: <repo>/docs).")

    def handle(self, *args, **opts):
        out = Path(opts["out"])
        (out / "postman").mkdir(parents=True, exist_ok=True)
        full, mobile = generate(mobile=False), generate(mobile=True)
        dump = lambda data: yaml.safe_dump(json.loads(json.dumps(data, default=str)), sort_keys=False, allow_unicode=True, width=120)
        (out / "openapi.yaml").write_text(dump(full))
        (out / "openapi-mobile.yaml").write_text(dump(mobile))
        collection = build_collection(json.loads(json.dumps(mobile, default=str)))
        target = out / "postman" / "Hospital-Management-Mobile-API.postman_collection.json"
        target.write_text(json.dumps(collection, indent=2, ensure_ascii=False))
        count = sum(len(f["item"]) for f in collection["item"])
        self.stdout.write(self.style.SUCCESS(
            f"Wrote {out / 'openapi.yaml'} ({len(full['paths'])} paths), {out / 'openapi-mobile.yaml'} ({len(mobile['paths'])} paths), "
            f"{target} ({count} requests)"))
