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


class TestUpdateScriptFieldAllowlist:
    """P0-08: update_script only changes an explicit set of business fields."""

    @pytest.mark.asyncio
    async def test_identity_and_audit_fields_are_not_updatable(self, test_db):
        from opendata.models.data_script import DataScript, ScriptFrequency
        from opendata.services.script_service import ScriptService

        script = DataScript(
            script_id="allowlist_1",
            script_name="Allowlist",
            category="stock",
            frequency=ScriptFrequency.DAILY,
        )
        test_db.add(script)
        await test_db.commit()

        service = ScriptService(test_db)
        # script_id is the positional lookup key; verify the other protected
        # identity/audit columns cannot be reassigned through kwargs.
        for forbidden in ("id", "created_at", "created_by", "updated_by"):
            with pytest.raises(ValueError, match="not updatable"):
                await service.update_script("allowlist_1", **{forbidden: "x"})

    @pytest.mark.asyncio
    async def test_module_path_update_is_validated(self, test_db):
        from opendata.models.data_script import DataScript, ScriptFrequency
        from opendata.services.script_service import ScriptService

        script = DataScript(
            script_id="allowlist_2",
            script_name="Allowlist2",
            category="stock",
            frequency=ScriptFrequency.DAILY,
        )
        test_db.add(script)
        await test_db.commit()

        service = ScriptService(test_db)
        with pytest.raises(ValueError):
            await service.update_script("allowlist_2", module_path="os.system")

    @pytest.mark.asyncio
    async def test_business_field_update_allowed(self, test_db):
        from opendata.models.data_script import DataScript, ScriptFrequency
        from opendata.services.script_service import ScriptService

        script = DataScript(
            script_id="allowlist_3",
            script_name="Before",
            category="stock",
            frequency=ScriptFrequency.DAILY,
        )
        test_db.add(script)
        await test_db.commit()

        service = ScriptService(test_db)
        updated = await service.update_script("allowlist_3", description="new desc")
        assert updated is not None and updated.description == "new desc"
