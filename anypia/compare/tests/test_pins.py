from hashlib import sha256
from io import BytesIO

import pytest

from fetch_ours import HERE, fetch, pins


def test_offline_restore(tmp_path):
    manifest = (HERE / "ours.tsv").read_bytes()
    (tmp_path / "ours.tsv").write_bytes(manifest)
    sources = {}
    for row in pins():
        path = HERE / "ours"
        if row["repository"].endswith("/policyengine-us"):
            path /= "policyengine-us"
        data = (path / row["path"]).read_bytes()
        assert sha256(data).hexdigest() == row["sha256"]
        url = "https://raw.githubusercontent.com/{repository}/{commit}/{path}".format(**row)
        sources[url] = data
    assert len(sources) == 36
    revisions = fetch(tmp_path, opener=lambda url: BytesIO(sources.pop(url)))
    assert not sources
    assert revisions == fetch(tmp_path, verify=True, opener=None)
    assert revisions["PolicyEngine/microcosm-dynamics"].startswith("c3b85a40")
    assert revisions["PolicyEngine/policyengine-us"].startswith("4e4999a3")
    target = tmp_path / "ours" / next(pins())["path"]
    original = target.read_bytes()
    with pytest.raises(ValueError, match="SHA-256"):
        fetch(tmp_path, opener=lambda _: BytesIO(b"bad"))
    assert target.read_bytes() == original
    target.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        fetch(tmp_path, verify=True)
