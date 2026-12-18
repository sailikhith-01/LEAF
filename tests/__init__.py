"""Keep test runs away from your real audit log, notes, reminders, routines and contacts."""
import atexit
import os
import shutil
import tempfile

_TMP = tempfile.mkdtemp(prefix="leaf-tests-")
os.environ.setdefault("LEAF_LOG_DIR", os.path.join(_TMP, "logs"))
os.environ.setdefault("LEAF_DATA_DIR", _TMP)
os.environ.setdefault("LEAF_ROUTINES_FILE", os.path.join(_TMP, "routines.json"))
os.environ.setdefault("LEAF_CONTACTS_FILE", os.path.join(_TMP, "contacts.json"))
os.environ.setdefault("LEAF_CONTACTS", "")
os.environ.setdefault("STT_ENGINES", "google")       # tests never load a real speech model
os.environ.setdefault("FAST_PATH", "1")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
