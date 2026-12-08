#!/usr/bin/env python3
"""Gate wrapper: the Network app's management permission cards, under node.

scripts/test_network_grant_cards.js loads the REAL system-apps/network/app.js in
a minimal DOM sandbox and checks each permission leads with its number and a
plain label, and that expired permissions and lapsed drafts leave the main list
for a collapsed Ended section. This wrapper exists so the container-free gate
list, which runs python files, can run it.
"""
import os
import subprocess
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    r = subprocess.run(["node", os.path.join(here, "test_network_grant_cards.js")],
                       capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
