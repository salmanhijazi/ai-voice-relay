"""Entry script for PyInstaller, which needs a plain script rather than a package's ``__main__``."""

from voicerelay.app import main

if __name__ == "__main__":
    main()
