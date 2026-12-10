"""Prepare the private fork's release assets from the checked factory output. Publishes nothing.

The normal factory and pages checks are reused; the staging directory is temporary, not a GitHub Pages site.
The layer, four environments, tagged installer and release manifest are the only output files.
"""
import argparse
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pages  # noqa: E402

REPO = "sanchopanda/hub-fork"
BASE = "https://github.com/" + REPO
PLATFORMS = {"mac-arm64", "mac-x64", "linux-arm64", "linux-x64"}
Refused = pages.Refused


def write(factory, out, notes=""):
    with open(os.path.join(factory, "release.json"), encoding="utf-8") as f:
        summary = json.load(f)
    tag = summary.get("tag", "")
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise Refused("factory output has no stable release tag")
    if set(summary.get("platforms") or {}) != PLATFORMS:
        raise Refused("private release requires all four Mac and Linux environments")
    layer = summary.get("layer") or {}
    layer_name = f"code-{tag[1:]}-open.tar.gz"
    if layer.get("version") != tag[1:] or (layer.get("archive") or {}).get("name") != layer_name:
        raise Refused("layer does not belong to the release tag")
    if any(p["archive"]["name"] != f"agents-hub-{tag}-open-{plat}.tar.gz"
           for plat, p in summary["platforms"].items()):
        raise Refused("environment does not belong to the release tag")
    if os.path.isdir(out) and os.listdir(out):
        raise Refused("output directory must be empty")
    assets = BASE + "/releases/download/" + tag
    with tempfile.TemporaryDirectory(prefix="hub-private-release-") as tmp:
        result = pages.write(factory, tmp, BASE, assets, notes=notes)
        stage = os.path.join(tmp, "pages")
        with open(os.path.join(stage, "v1", "releases.json"), encoding="utf-8") as f:
            doc = json.load(f)
        doc["channels"]["stable"]["layer"]["url"] = assets + "/" + layer_name
        with open(os.path.join(stage, "install.sh"), "rb") as f:
            script = f.read()
        marker = b"\nPRIVATE_PIN=''\n"
        if script.count(marker) != 1:
            raise Refused("installer has no unique private release pin")
        script = script.replace(marker, f"\nPRIVATE_PIN='{tag}'\n".encode("ascii"))
        os.makedirs(out, exist_ok=True)
        for name in result["release"]:
            pages._place(os.path.join(tmp, "release", name), os.path.join(out, name))
        pages._place(os.path.join(stage, "v1", "layer", layer_name), os.path.join(out, layer_name))
        pages._write(os.path.join(out, f"releases-{tag}.json"), json.dumps(doc, indent=1).encode() + b"\n")
        pages._write(os.path.join(out, f"install-{tag}.sh"), script)
    return sorted(os.listdir(out))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("factory")
    ap.add_argument("--out", required=True)
    ap.add_argument("--notes")
    args = ap.parse_args()
    try:
        notes = ""
        if args.notes:
            with open(args.notes, encoding="utf-8") as f:
                notes = f.read()
        for name in write(args.factory, args.out, notes):
            print(name)
    except (Refused, OSError, ValueError, KeyError) as e:
        sys.exit(f"private_bundle.py: {e}")


if __name__ == "__main__":
    main()
