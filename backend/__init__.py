import sys as _sys

# On Windows, output piped to an IDE console or a file may use a legacy code page
# (cp1252) that can't encode every character; never crash just because of a print.
if _sys.platform == "win32":
    for _stream in (_sys.stdout, _sys.stderr):
        try:
            _stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
