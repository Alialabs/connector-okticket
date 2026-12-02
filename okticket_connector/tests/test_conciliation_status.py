# Copyright 2026 Alia Technologies, S.L. - http://www.alialabs.com
# @author: Alia
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from unittest.mock import MagicMock

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestConciliationStatus(TransactionCase):
    """OkTicket's reconciliation status is recorded with its panel label.

    OkTicket's reconciliation module reports ``conciliation_status`` on the
    expenses tied to a card movement and leaves the key out on the rest.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.backend = cls.env["okticket.backend"].create(
            {
                "name": "Backend de conciliación",
                "http_client_conn_url": "example.invalid",
                "base_url": "https://example.invalid/v2/public",
                "image_base_url": "https://example.invalid/v2/public",
                "auth_uri": "/oauth/token",
                "uri_op_path": "/api",
                "api_login": "test",
                "api_password": "test",
                "oauth_client_id": "1",
                "oauth_secret": "test",
                "grant_type": "password",
                "scope": "*",
                "company_id": cls.env.company.id,
            }
        )

    def _mapped(self, record):
        with self.backend.work_on("okticket.hr.expense") as work:
            importer = work.component(usage="importer")
            return importer.okticket_conciliation_status(record) or {}

    def test_value_is_recorded_as_sent(self):
        self.assertEqual(
            self._mapped({"_id": "a", "conciliation_status": 4}),
            {"okticket_conciliation_status": "4"},
        )

    def test_zero_is_a_value_not_an_absence(self):
        self.assertEqual(
            self._mapped({"_id": "a", "conciliation_status": 0}),
            {"okticket_conciliation_status": "0"},
        )

    def test_every_value_has_a_label(self):
        labels = dict(
            self.env["hr.expense"]._fields["okticket_conciliation_status"].selection
        )
        for value in range(6):
            self.assertEqual(
                self._mapped({"_id": "a", "conciliation_status": value}),
                {"okticket_conciliation_status": str(value)},
            )
            self.assertIn(str(value), labels)

    def test_unknown_value_writes_nothing(self):
        # A status OkTicket adds later must not break the expense import.
        with self.assertLogs(level="WARNING"):
            self.assertEqual(
                self._mapped({"_id": "a", "conciliation_status": 9}), {}
            )

    def test_missing_key_writes_nothing(self):
        # An omitted key must not wipe a status received earlier.
        self.assertEqual(self._mapped({"_id": "a"}), {})
        self.assertEqual(self._mapped({"_id": "a", "conciliation_status": None}), {})

    def test_the_listing_does_not_drop_it(self):
        with self.backend.work_on("okticket.hr.expense") as work:
            adapter = work.component(usage="backend.adapter")
            adapter._auth = lambda force=False: True
            adapter.okticket_api = MagicMock()
            adapter.okticket_api.find_expenses.return_value = {
                "result": [], "log": {"msg": "GET /expenses"},
            }
            adapter.search()
            params = adapter.okticket_api.find_expenses.call_args.kwargs["params"]
        # The listing asks for the whole record. Should a ``fields``
        # projection ever be added, it must keep the reconciliation status.
        if "fields" in params:
            self.assertIn("conciliation_status", params["fields"].split(","))

    # Views: the field only shows when the company enables it.

    VIEWS = [
        ("hr_expense.hr_expense_view_form", "form"),
        ("hr_expense.hr_expense_view_expenses_analysis_tree", "list"),
    ]

    def _archs(self):
        archs = []
        for xmlid, view_type in self.VIEWS:
            view = self.env.ref(xmlid)
            archs.append(
                self.env[view.model].get_view(view.id, view_type)["arch"]
            )
        return archs

    def test_hidden_unless_the_company_shows_it(self):
        self.env.company.okticket_show_conciliation = False
        for arch in self._archs():
            self.assertNotIn("okticket_conciliation_status", arch)

    def test_shown_when_the_company_enables_it(self):
        # Asked first with the option off, so a view cached without the
        # company in its key would keep hiding the field.
        self.env.company.okticket_show_conciliation = False
        self._archs()
        self.env.company.okticket_show_conciliation = True
        for arch in self._archs():
            self.assertIn("okticket_conciliation_status", arch)

    def test_list_column_starts_hidden(self):
        self.env.company.okticket_show_conciliation = True
        list_arch = self._archs()[1]
        self.assertIn(
            '<field name="okticket_conciliation_status" optional="hide"', list_arch
        )
