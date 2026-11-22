"""Iter4 P0-08: dynamic script import is confined to the managed namespace."""

from __future__ import annotations

import pytest

from opendata.services.script_service import _validate_script_module_path


@pytest.mark.parametrize(
    "bad",
    [
        "os",
        "os.system",
        "subprocess",
        "opendata.core.config",
        "opendata.api.auth",
        "opendata.data_fetch.scripts..evil",
        "/etc/passwd",
        "../secret",
        "opendata/../core",
        "bad name",
        "",
    ],
)
def test_outside_namespace_rejected(bad):
    with pytest.raises(ValueError):
        _validate_script_module_path(bad)


@pytest.mark.parametrize(
    "good",
    [
        "opendata.data_fetch.scripts.stocks.daily.stock_zh_a_hist",
        "opendata.data_fetch.scripts.funds.weekly.money_fund_hist_em",
    ],
)
def test_managed_namespace_accepted(good):
    # Validation passes; actual import is not attempted by the helper.
    assert _validate_script_module_path(good) is None
