"""Gera DEBIAN/control a partir de debian/control (usado por `make deb`)."""
import os
import re
import sys

src, version, root = sys.argv[1], sys.argv[2], sys.argv[3]
paragraphs = [p for p in open(src, encoding="utf-8").read().split("\n\n") if p.strip()]


def parse(par):
    fields, key = {}, None
    for line in par.splitlines():
        if line.startswith((" ", "\t")) and key:
            fields[key] += "\n" + line
        elif ":" in line:
            key, val = line.split(":", 1)
            fields[key] = val.strip()
    return fields


source, binary = parse(paragraphs[0]), parse(paragraphs[1])
size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(root) for f in fs) // 1024
depends = ", ".join(d.strip() for d in binary.get("Depends", "").replace("\n", " ").split(",")
                    if d.strip() and not d.strip().startswith("${"))
out = [
    ("Package", binary["Package"]), ("Version", version), ("Architecture", binary["Architecture"]),
    ("Maintainer", source["Maintainer"]), ("Installed-Size", str(size)), ("Depends", depends),
    ("Recommends", re.sub(r"\s+", " ", binary.get("Recommends", ""))),
    ("Section", source.get("Section", "admin")), ("Priority", source.get("Priority", "optional")),
    ("Homepage", source.get("Homepage", "")), ("Description", binary["Description"]),
]
for k, v in out:
    if v:
        print("%s: %s" % (k, v))
