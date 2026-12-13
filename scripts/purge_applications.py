"""Delete expired application drafts and submissions now (the app also does this by itself).

    python -m scripts.purge_applications
    docker compose exec app python -m scripts.purge_applications

Prints counts only, never personal data.
"""

from app.services import applications


def main() -> None:
    counts = applications.purge_now()
    print(
        f"Deleted {counts['drafts']} expired draft(s) and "
        f"{counts['submitted']} expired submission(s)."
    )


if __name__ == "__main__":
    main()
