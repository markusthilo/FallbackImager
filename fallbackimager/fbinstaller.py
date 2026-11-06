#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Moved to python3 make-fbimage/ (project dir make-fbimage/__main__.py)."""

import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.execv(sys.executable, [sys.executable, str(root / "make-fbimage")] + sys.argv[1:])
