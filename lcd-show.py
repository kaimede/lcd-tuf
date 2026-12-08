# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

#!/usr/bin/env python3
"""Envoltorio retrocompatible del antiguo lcd-show.py.

La logica ahora vive en el paquete lcdtuf/. Este script mantiene los flags
historicos para que los comandos del README sigan funcionando.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lcdtuf.cli import legacy_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(legacy_main())
