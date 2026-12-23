# tests/test_config.py
# Copyright (C) 2024 - present the PythonAccounting authors and contributors
# <see AUTHORS file>
#
# This module is part of PythonAccounting and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

from python_accounting.config import Config, default_configuration


def test_configure_dates():
    """Configuring dates sets the report date formats and leaves hashing unchanged."""
    configuration = Config(config_file=default_configuration)
    hashing = dict(configuration.hashing)

    configuration.configure_dates(short="%d/%m/%Y", long="%B %d, %Y")

    assert configuration.dates == {"short": "%d/%m/%Y", "long": "%B %d, %Y"}
    assert configuration.hashing == hashing
