"""What the web UI and the scripts have to repeat from the proxy's own code."""

import re
import unittest
from pathlib import Path

from socks4mybox.database import DAYS_SHOWN
from socks4mybox.passwords import LONGEST_PASSWORD, SHORTEST_PASSWORD
from socks4mybox.restart import LEAST_MEMORY, MOST_MEMORY, MOST_UDP_PORTS
from socks4mybox.settings import FEWEST_WRONG_PASSWORDS, MOST_WRONG_PASSWORDS

ROOT = Path(__file__).parent.parent


def found(path, pattern):
    return set(re.findall(pattern, (ROOT / path).read_text()))


class SameEverywhereTests(unittest.TestCase):
    def test_limits(self):
        for path, pattern, limit in (
            ("webui/src/useUserDialogs.tsx", r"minLength=\{(\d+)\}", SHORTEST_PASSWORD),
            ("webui/src/useUserDialogs.tsx", r"At least (\d+) char", SHORTEST_PASSWORD),
            ("webui/src/settings/PasswordCard.tsx", r"minLength=\{(\d+)\}", SHORTEST_PASSWORD),
            ("webui/src/settings/PasswordCard.tsx", r"At least (\d+) char", SHORTEST_PASSWORD),
            ("webui/src/settings/PasswordCard.tsx", r"maxLength=\{(\d+)\}", LONGEST_PASSWORD),
            ("deploy/project.sh", r'"\$\{#password\}" -ge (\d+)', SHORTEST_PASSWORD),
            ("webui/src/settings/RestartCard.tsx", r"\bmin=\{(\d+)\}", LEAST_MEMORY),
            ("webui/src/settings/RestartCard.tsx", r"\bmax=\{(\d+)\}", MOST_MEMORY),
            ("deploy/apply-settings.sh", r'PROXY_MEMORY\).* -ge (\d+)', LEAST_MEMORY),
            ("deploy/apply-settings.sh", r'PROXY_MEMORY\).* -le (\d+)', MOST_MEMORY),
            ("deploy/apply-settings.sh", r"\)\) -lt (\d+)", MOST_UDP_PORTS),
            (
                "webui/src/settings/LimitsCard.tsx",
                r"min=\{(\d+)\}\s+max=\{\d+\}",
                FEWEST_WRONG_PASSWORDS,
            ),
            ("webui/src/settings/LimitsCard.tsx", r"max=\{(\d+)\}", MOST_WRONG_PASSWORDS),
            ("webui/src/components/DaysChart.tsx", r"const DAYS = (\d+)", DAYS_SHOWN),
        ):
            with self.subTest(path=path, pattern=pattern):
                self.assertEqual(found(path, pattern), {str(limit)})

    def test_the_site_map_has_every_call(self):
        calls = found("webui/public/sitemap.xml", r'path="(/api/[^"]+)"')
        served = found("socks4mybox/control.py", r'"(/api/[a-z/-]+)"')
        served.remove("/api/health")  # for Docker, not for a page
        exports = {path for path in served if path.startswith("/api/export/")}
        # One entry stands for all of them, but a page may name its own.
        self.assertIn("/api/export/…", calls)
        self.assertEqual(calls - exports - {"/api/export/…"}, served - exports)
