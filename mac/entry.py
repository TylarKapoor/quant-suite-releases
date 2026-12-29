"""Where the Mac app starts (as packaging/entry.py is on Windows)."""

import multiprocessing

from chroma.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
