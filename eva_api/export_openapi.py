"""python -m eva_api.export_openapi > docs/api/openapi.json  (no database, no tokens needed)."""
import json
import sys

from eva_api.app import create_app


def main():
    sys.stdout.write(json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
