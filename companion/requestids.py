"""Request IDs are scoped to a request kind and full specification, never global."""
import json


def key(kind, spec, req):
    return kind, spec, req


def storage_key(kind, spec, req):
    return json.dumps(key(kind, spec, req), ensure_ascii=True, separators=(',', ':'))
