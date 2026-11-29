"""The WSGI app for gunicorn: gunicorn cgp.wsgi:app"""

import faulthandler
import logging
import os
import signal

from .app import create_app

# rrdtool and request errors go to gunicorn's error log, i.e. docker logs.
# CGP_LOG_LEVEL=DEBUG also logs every rrdtool run with its time and size.
gunicorn_logger = logging.getLogger("gunicorn.error")
level = logging.getLevelNamesMapping().get(os.environ.get("CGP_LOG_LEVEL", "").upper(), logging.INFO)
logging.basicConfig(level=level, handlers=gunicorn_logger.handlers or None)

# `kill -USR2 <worker pid>` prints what every thread of the worker is doing,
# for a worker that is stuck or busy (see cgp-diag). gunicorn loads the app
# in each worker after setting up its own signals, so this stays in place.
if hasattr(signal, "SIGUSR2"):
    faulthandler.register(signal.SIGUSR2, all_threads=True)

app = create_app()
