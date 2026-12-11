"""Slide Diction Fresh -- single merged application.

One PySide6 application.  Slide Diction provides the GUI and all of its
features; the user's own offline translation software (v4) is merged in
as `translation_engine`, and Slide Diction's **Translate** button runs its
built-in offline English->Bangla PDF translation and feeds the result
into Slide Diction's normal translated-PDF pipeline.  There is no second
application, no separate server, no Node.js, and no need to paste into
an external AI for translation.  The previously merged translator-main
has been removed.

First run shows an **Add the extension** option (standalone
`add_extension.html`, easy to edit) instead of asking to connect Claude.
Microsoft Edge is opened specifically for the extension and for
Google Classroom, even if another browser is the default.
"""
from __future__ import annotations

import os
import sys

# Make sibling modules importable regardless of launch directory.
_HERE = os.path.dirname(os.path.abspath(__file__))
if not os.path.exists(os.path.join(_HERE, "slidediction.py")):
    _ENGINE = os.path.join(_HERE, "translation_engine")
    if os.path.exists(os.path.join(_ENGINE, "slidediction.py")):
        sys.path.insert(0, _ENGINE)

# QtWebEngine sandbox disabled inside the single app.
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from slidediction import main  # noqa: E402

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise



