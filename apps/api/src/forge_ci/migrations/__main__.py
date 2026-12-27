from argparse import ArgumentParser

from alembic import command

from . import migration_config


def main() -> None:
    parser = ArgumentParser()
    parser.add_argument("action", choices=["upgrade", "downgrade"])
    parser.add_argument("revision")
    args = parser.parse_args()
    run = command.upgrade if args.action == "upgrade" else command.downgrade
    run(migration_config(), args.revision)


if __name__ == "__main__":
    main()
