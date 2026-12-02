import logging

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Values from OkTicket
_payment_method_selection = [
    ("efectivo", "Cash"),
    ("tarjeta", "Business card"),
    ("cheque", "Bank check"),
    ("tarjeta-gas", "Fuel card"),
    ("transferencia", "Transfer"),
    ("paypal", "Paypal"),
    ("na", "N.A."),
]

# Values of OkTicket's ``conciliation_status``, labelled as its admin panel does.
# Kept as strings: the column already stores the raw value as text.
_conciliation_status_selection = [
    ("0", "Pending"),
    ("1", "Reconciled"),
    ("2", "Mismatched"),
    ("3", "Not reconcilable"),
    ("4", "Reconciled by OkTicket card"),
    ("5", "Reconciled externally"),
]


def _okticket_drop_conciliation(model, arch):
    """Remove the OkTicket reconciliation field unless the company shows it.

    Done on the server so it covers every view that carries the field, the
    expense lines embedded in the expense sheet included. The company is part
    of the view cache key, see ``_get_view_cache_key``.
    """
    if not model.env.company.okticket_show_conciliation:
        for node in arch.xpath("//field[@name='okticket_conciliation_status']"):
            node.getparent().remove(node)
    return arch


class HrExpense(models.Model):
    _inherit = "hr.expense"
    _description = "HR Expense"

    payment_method = fields.Selection(
        _payment_method_selection,
        string="Payment method",
        readonly=True,
        copy=False,
        index=True,
        tracking=True,
        default="na",
    )
    okticket_vat = fields.Char(string="VAT Number")
    okticket_partner_name = fields.Char(string="Partner Name")
    okticket_remote_path = fields.Char(string="Remote Path")
    okticket_remote_uri = fields.Char(string="Remote URI")
    okticket_status = fields.Selection(
        [
            ("confirmed", "Confirmed"),
            ("pending", "Pending"),
        ],
        string="Status",
        readonly=True,
        copy=False,
        index=True,
        tracking=True,
        default="pending",
    )

    # Set by OkTicket's reconciliation module. Expenses not linked to a card
    # movement do not carry it and stay empty.
    okticket_conciliation_status = fields.Selection(
        _conciliation_status_selection,
        string="OkTicket Reconciliation",
        readonly=True,
        copy=False,
        index=True,
        help="Reconciliation status reported by OkTicket for this expense. "
        "Empty when OkTicket does not report one.",
    )

    is_invoice = fields.Boolean(string="Is invoice", default=False)
    okticket_deleted = fields.Boolean(string="Deleted in Okticket", default=False)

    okticket_response = fields.Text(string="Okticket Response")
    okticket_report_id = fields.Char(
        string="OkTicket Report ID",
        readonly=True,
        copy=False,
        help="Identifier of the OkTicket report (expense sheet) this expense"
        " belongs to in OkTicket",
    )
    okticket_report_name = fields.Char(
        string="OkTicket Report Name",
        readonly=True,
        copy=False,
        help="Name of the OkTicket report (expense sheet) this expense"
        " belongs to in OkTicket. Useful to filter and group expenses by"
        " their original report.",
    )

    analytic_account_id = fields.Many2one(
        string="Analytic account from OkTicket",
        comodel_name="account.analytic.account",
        store=True,
        help="Cost center (analytical account) from OkTicket synchronization",
    )

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        return _okticket_drop_conciliation(self, arch), view

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type="form", **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return key + (self.env.company.okticket_show_conciliation,)

    def _okticket_is_synchronised(self):
        """Whether this expense came from OkTicket.

        ``okticket_response`` and not the binding: the binding is created after
        the expense, through ``_inherits``, so while the expense is being
        created -- which is when ``tax_ids`` is precomputed -- it does not exist
        yet, and the raw response is already there.
        """
        self.ensure_one()
        return bool(self.okticket_response or self.okticket_bind_ids)

    @api.depends("product_id", "company_id")
    def _compute_tax_ids(self):
        """An expense synchronised from OkTicket never inherits product taxes.

        Odoo fills ``tax_ids`` from the product's supplier taxes and then books
        them as deductible VAT when the expense is posted, which Spanish law
        does not allow without an invoice. The importer already clears them;
        this keeps them cleared when the product is changed on the form
        afterwards. A tax typed in by hand is kept until the product changes
        again.
        """
        synchronised = self.filtered(lambda exp: exp._okticket_is_synchronised())
        synchronised.tax_ids = [Command.clear()]
        return super(HrExpense, self - synchronised)._compute_tax_ids()

    @api.depends(
        "amount_residual",
        "account_move_id.state",
        "account_move_id.payment_state",
        "approval_state",
    )
    def _compute_state(self):
        """
        Checks if the expense is in draft state and has okticket_deleted = True.
        If true, removes the expense.
        """
        super()._compute_state()
        self._remove_deleted_draft_expenses()

    def _remove_deleted_draft_expenses(self):
        expenses_to_unlink = self.filtered(
            lambda exp: exp.okticket_deleted and exp.state == "draft"
        )
        if expenses_to_unlink:
            expenses_to_unlink.unlink()

    def unlink(self):
        self._check_unlink_conditions()
        self._log_expense_unlink_op()
        return super().unlink()

    def _check_unlink_conditions(self):
        for expense in self:
            if expense.state != "draft":
                raise UserError(
                    _(
                        "Deleting expenses in a state different from draft"
                        " is not allowed."
                    )
                )

    def _log_expense_unlink_op(self):
        if self:
            msg = self._generate_unlink_log_message()
            self.env["log.event"].add_event(
                {
                    "backend_id": False,
                    "msg": msg,
                }
            )

    def _generate_unlink_log_message(self):
        user_info = f"User {self.env.user.name} [ID: {self.env.uid}]"
        expense_info = " | ".join(
            [f"ID: {exp.id} - OKTICKET_ID: {exp.okticket_expense_id}" for exp in self]
        )
        return f"{user_info} has deleted the following expenses: {expense_info}"

