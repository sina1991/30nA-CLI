"""Run the authenticated 30na web panel."""
from thirtyna.core import parser

SWITCH = "-web"
NAME = "HTTPS Web Panel"


def run(argv):
    cli = parser(SWITCH, NAME, "Example: 30na -web -run")
    cli.add_argument("-run", action="store_true", required=True)
    cli.parse_args(argv)
    from thirtyna.web.server import run as serve
    serve()
