# -*- coding: utf-8 -*-
import os

os.environ['UNITTEST'] = 'true'

# Trigger the ceph_module mock in mgr/tests/__init__.py
import tests  # noqa: F401, E402
