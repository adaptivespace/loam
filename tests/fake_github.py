"""Stand-in for curl in tests/test_install.py: github.com's releases, from $FAKE_GITHUB/<owner>/<name>/<version>/<asset>,
and /releases/latest leading to the version in $FAKE_GITHUB/<owner>/<name>/latest. Only the calls install/*.sh make:
-o FILE, -w '%{url_effective}' or '%{http_code}', the rest of their flags taken as given. Anything else is a host it
can't resolve, an asset that isn't there a 404 (curl -f's exit 22, -w written all the same). Every URL asked for is appended to $FAKE_GITHUB/../curl.log."""

import os
import re
import sys
from pathlib import Path

root = Path(os.environ["FAKE_GITHUB"])
args, out, written, url = sys.argv[1:], None, None, ""
i = 0
while i < len(args):
    if args[i] in ("-o", "-w", "--retry", "--proto", "--connect-timeout", "--max-time"):
        out = args[i + 1] if args[i] == "-o" else out
        written = args[i + 1] if args[i] == "-w" else written
        i += 2
        continue
    if not args[i].startswith("-"):
        url = args[i]
    i += 1
with open(root.parent / "curl.log", "a") as log:
    log.write(url + "\n")

if not (m := re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/releases/(?:latest|download/([^/]+)/([^/]+))", url)):
    sys.exit(f"curl: (6) Could not resolve host: {url}")
repo, version, asset = m.groups()


def not_found():
    print("curl: (22) The requested URL returned error: 404", file=sys.stderr)
    if written:
        sys.stdout.write(written.replace("%{url_effective}", url).replace("%{http_code}", "404"))
    sys.exit(22)


if version is None:
    newest = root / repo / "latest"
    if not newest.is_file():
        not_found()
    body, effective = b"", f"https://github.com/{repo}/releases/tag/{newest.read_text().strip()}"
else:
    file = root / repo / version / asset
    if not file.is_file():
        not_found()
    body, effective = file.read_bytes(), url
if out and out != "/dev/null":
    Path(out).write_bytes(body)
elif not out:
    sys.stdout.buffer.write(body)
if written:
    sys.stdout.write(written.replace("%{url_effective}", effective).replace("%{http_code}", "200"))
