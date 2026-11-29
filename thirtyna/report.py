"""Shared compact, full and JSON reports for inspection commands."""
import json


def add_format_options(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-FULL", "-full", dest="format", action="store_const",
                       const="full", help="Show all diagnostic fields")
    group.add_argument("-json", dest="format", action="store_const",
                       const="json", help="Return structured JSON")
    parser.set_defaults(format="compact")


def endpoint(host, port):
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{host}:{port}"


def render(rows, output_format, compact, full):
    if output_format == "json":
        print(json.dumps(rows, ensure_ascii=False))
        return
    format_row = full if output_format == "full" else compact
    for row in rows:
        print(format_row(row))
