"""One-time administrator creation without storing a plaintext password in code."""

import argparse
import getpass

from app.identity import IdentityStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the first Wind system administrator")
    parser.add_argument("username")
    parser.add_argument("name")
    args = parser.parse_args()
    password = getpass.getpass("Initial administrator password: ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    if IdentityStore().bootstrap(args.username, args.name, password):
        print("Administrator created. Enrol an authenticator at first sign-in.")
    else:
        raise SystemExit("An account already exists; bootstrap did not change any passwords")


if __name__ == "__main__":
    main()
