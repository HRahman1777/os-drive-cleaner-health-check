import sys


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[1] == "--admin-tasks":
        from cleaner.cleaning import admin_main
        return admin_main(sys.argv[2:])
    from cleaner.ui.window import run
    return run()


if __name__ == "__main__":
    sys.exit(main())
