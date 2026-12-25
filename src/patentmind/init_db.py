from .database import build_engine, initialize_database


def main() -> None:
    engine = build_engine()
    initialize_database(engine)
    print("PatentMind database initialized.")


if __name__ == "__main__":
    main()

