# Used by Install.bat: prints this Python's path if it's new enough (3.10+) to run the app.
import sys

if sys.version_info >= (3, 10):
    print(sys.executable)
