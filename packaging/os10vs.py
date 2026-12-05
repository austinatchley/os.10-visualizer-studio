"""PyInstaller entry point for the os.10.vs desktop app (#121).

`freeze_support()` must run before anything else: the render worker pool
(forkserver/spawn) re-launches this executable for its workers, and this call
is what turns those launches into workers instead of new app windows.
"""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from vp.desktop import main

    sys.exit(main())
