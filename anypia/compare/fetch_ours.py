"""Restore the two source trees pinned in ours.tsv, or check an offline copy."""

import argparse
import csv
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent


def pins(root=HERE):
    with (root / "ours.tsv").open() as source:
        yield from csv.DictReader(source, delimiter="\t")


def fetch(root=HERE, *, verify=False, opener=urlopen):
    revisions = {}
    for row in pins(root):
        repo, commit, path = row["repository"], row["commit"], row["path"]
        target = root / "ours"
        if repo == "PolicyEngine/policyengine-us":
            target /= "policyengine-us"
        target /= path
        if verify:
            data = target.read_bytes()
        else:
            with opener(f"https://raw.githubusercontent.com/{repo}/{commit}/{path}") as source:
                data = source.read()
        if sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {target}")
        if not verify:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        revisions[repo] = commit
    return revisions


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    for repo, revision in fetch(verify=parser.parse_args().verify).items():
        print(repo, revision)
