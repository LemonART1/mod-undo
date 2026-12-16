# -*- coding: utf-8 -*-
"""Entry point for the PyInstaller build."""
import sys

from modundo.app import main

if __name__ == "__main__":
    sys.exit(main())
